"""
Agent Brain: one agent, native tool calling, several steps.
===========================================================

Replaces the old "keyword picks one of five sub-agents, model writes JSON as text,
max 3 steps" loop with:

  * one agent that can reach every tool in core_tools.TOOL_REGISTRY
  * native function calling (OpenAI-style `tools`, which Groq's gpt-oss models support)
  * up to ALFRED_AGENT_MAX_STEPS model calls, so "find X, then do Y with it" finishes
  * the final answer streamed sentence by sentence to TTS

Groq's free tier allows 8,000 tokens a minute per model, so the full catalogue
(91 tools) can't ride along on every call. Each request gets the ~10 tools whose
descriptions are closest to it (local MiniLM embeddings, the same model semantic
memory uses), plus a find_tools() meta-tool the model can call to pull in more.

Tools still run through core_tools.execute_tool, so the confirmation gate, the
notch approval card and Telegram approvals all behave exactly as before.
"""

import inspect
import json
import os
import re
import threading
import time
from datetime import datetime

import numpy as np

import shared

MAX_STEPS = int(os.getenv("ALFRED_AGENT_MAX_STEPS", "6"))
TOP_K_TOOLS = int(os.getenv("ALFRED_AGENT_TOOLS", "8"))
REASONING = os.getenv("ALFRED_AGENT_REASONING", "low")
RESULT_CHARS = 1500           # tool output fed back to the model; keeps us under the TPM cap
HISTORY_MESSAGES = 8

# Never offered to the free-form agent: wiping memory or installing code should be an explicit command
EXCLUDED_TOOLS = {"clear_all_memories", "install_community_skill", "learn_new_skill"}

# Offered on every request: cheap, and the usual way into anything the index misses
ALWAYS_TOOLS = ("search_web", "recall_memories")

# Tools that only make sense together: if one matches strongly, offer the whole set,
# so "find a free slot and block it" also gets create_calendar_event
FAMILIES = (
    ("get_calendar_events", "create_calendar_event", "delete_calendar_event", "find_focus_slots",
     "detect_schedule_conflicts", "get_quick_agenda"),
    ("set_dynamic_reminder", "add_reminder", "list_reminders", "complete_reminder", "delete_reminder"),
    ("play_music", "play_music_by_mood", "play_user_daily_rotation", "get_now_playing", "spotify_pause",
     "spotify_resume", "spotify_skip", "spotify_previous"),
    ("create_file", "delete_file", "rename_file", "move_file", "organize_workspace"),
    ("list_browser_tabs", "close_browser_tab", "switch_browser_tab", "open_browser_tab", "read_browser_tab"),
    ("get_unread_emails", "triage_inbox", "draft_email_reply"),
    ("analyze_screen", "read_screen_text", "get_screen_info", "take_screenshot"),
    ("mouse_move_and_click", "keyboard_type", "keyboard_press", "keyboard_hotkey"),
    ("git_status_diff", "git_smart_commit"),
    ("remember_fact", "forget_fact", "recall_memories", "journal_entry", "read_journal"),
    ("get_stock_quote", "forecast_stock"),
    ("set_volume", "toggle_system_volume", "set_brightness", "get_brightness"),
)
FAMILY_TRIGGER_RANK = 4   # a family joins when one of its tools ranks this high
MAX_TOOLS = 18

# Slow tools get a short spoken "one moment" so silence doesn't feel like a hang
SLOW_TOOLS = {
    "search_web", "deep_research_swarm", "analyze_screen", "get_news", "daily_briefing", "triage_inbox",
    "forecast_stock", "get_daily_executive_dossier", "stealth_fetch_url", "read_browser_tab",
    "reverse_face_search", "get_geo_news", "fetch_instagram_posts", "read_screen_text",
}

# Registry entries that are lambdas or have no docstring
DESCRIPTION_OVERRIDES = {
    "recall_memories": ("Search long-term memory: past conversations, facts about the user, and things noticed "
                        "on camera (who visited, when).", {"query": "what to look for"}),
    "run_routine": ("Run one of the user's saved routines (workflow macros) by name.", {"routine_name": "routine name"}),
    "create_routine": ("Create a new saved routine from a plain-language description.", {"prompt": "what the routine should do"}),
    "query_knowledge_graph": ("Look up what is known about a person, project or thing in the knowledge graph.",
                              {"entity_name": "the entity"}),
    "extract_knowledge_from_text": ("Extract people, projects and relationships from text into the knowledge graph.",
                                    {"text": "source text"}),
}

FIND_TOOLS_SCHEMA = {
    "type": "function",
    "function": {
        "name": "find_tools",
        "description": ("Search the full tool catalogue when none of the listed tools fits. Returns matching tools, "
                        "which become callable on your next step."),
        "parameters": {
            "type": "object",
            "properties": {"need": {"type": "string", "description": "what you need to do, in a few words"}},
            "required": ["need"],
        },
    },
}

_PY_TO_JSON = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


# ── Tool catalogue ─────────────────────────────────────────────────────────

def _doc_summary(fn) -> str:
    doc = inspect.getdoc(fn) or ""
    para = doc.split("\n\n")[0]
    text = " ".join(line.strip() for line in para.splitlines() if line.strip())
    return text[:240]


def _doc_params(fn) -> dict:
    """'Args:' style lines -> {param: description}."""
    out = {}
    doc = inspect.getdoc(fn) or ""
    for line in doc.splitlines():
        m = re.match(r"\s*(\w+)\s*(?:\([^)]*\))?\s*:\s*(.+)", line)
        if m and m.group(1).lower() not in ("args", "returns", "example", "examples", "note", "raises"):
            out.setdefault(m.group(1), m.group(2).strip()[:120])
    return out


def _schema(name: str, fn) -> dict:
    override = DESCRIPTION_OVERRIDES.get(name)
    description = override[0] if override else (_doc_summary(fn) or name.replace("_", " "))
    param_docs = dict(override[1]) if override else _doc_params(fn)
    props, required = {}, []
    try:
        sig = inspect.signature(fn)
        params = sig.parameters.values()
    except (TypeError, ValueError):
        params = []
    for p in params:
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or p.name == "self":
            continue
        ann = p.annotation if p.annotation is not inspect.Parameter.empty else (
            type(p.default) if p.default not in (inspect.Parameter.empty, None) else str)
        prop = {"type": _PY_TO_JSON.get(ann, "string")}
        if prop["type"] == "array":
            prop["items"] = {"type": "string"}
        if p.name in param_docs:
            prop["description"] = param_docs[p.name]
        props[p.name] = prop
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


class _ToolIndex:
    def __init__(self):
        self._lock = threading.Lock()
        self._built_for = None
        self.schemas = {}
        self._names = []
        self._matrix = None
        self._word_weight = {}

    def _build(self):
        from tools import core_tools
        registry = core_tools.TOOL_REGISTRY
        key = tuple(sorted(registry))
        if self._built_for == key:
            return
        schemas = {}
        for name, fn in registry.items():
            if name in EXCLUDED_TOOLS or fn is None:
                continue
            try:
                schemas[name] = _schema(name, fn)
            except Exception as e:
                print(f"[Agent] Skipping tool {name}: {e}")
        names = list(schemas)
        vectors = []
        try:
            import memory_engine
            for n in names:
                d = schemas[n]["function"]["description"]
                vectors.append(memory_engine._generate_embedding(f"{n.replace('_', ' ')}: {d}") or [])
            if vectors and all(len(v) == len(vectors[0]) and v for v in vectors):
                m = np.asarray(vectors, dtype=np.float32)
                m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
            else:
                m = None
        except Exception as e:
            print(f"[Agent] Tool embeddings unavailable, using keyword matching: {e}")
            m = None
        # A word shared by many tool names ("get", "set", "list") says little about which tool is
        # meant; a word only one tool has ("brightness") says a lot. Weight the name bonus by rarity.
        counts = {}
        for n in names:
            for w in set(n.split("_")):
                counts[w] = counts.get(w, 0) + 1
        self._word_weight = {w: 0.25 / (c ** 0.5) for w, c in counts.items()}
        self.schemas, self._names, self._matrix, self._built_for = schemas, names, m, key

    def warm(self):
        with self._lock:
            self._build()

    def search(self, query: str, k: int) -> list:
        with self._lock:
            self._build()
            names, matrix, weight = self._names, self._matrix, self._word_weight
        if not names:
            return []
        words = set(re.findall(r"[a-z]+", query.lower()))
        # Keyword overlap with the tool name is a strong, cheap signal ("weather" -> check_weather)
        bonus = np.array([sum(weight.get(w, 0.0) for w in words & set(n.split("_"))) for n in names],
                         dtype=np.float32)
        if matrix is not None:
            try:
                import memory_engine
                q = np.asarray(memory_engine._generate_embedding(query) or [], dtype=np.float32)
                if q.size == matrix.shape[1]:
                    q /= np.linalg.norm(q) + 1e-9
                    scores = matrix @ q + bonus
                    return [names[i] for i in np.argsort(-scores)[:k]]
            except Exception:
                pass
        order = np.argsort(-bonus)
        return [names[i] for i in order[:k]]


TOOLS = _ToolIndex()


_RE_CLAUSE = re.compile(r"\b(?:and then|and|then|if|after that|once|when)\b|[,;]")


def select_tools(query: str, k: int = TOP_K_TOOLS) -> list:
    """Top-k by similarity, plus the whole family of any strongly matching tool, plus ALWAYS_TOOLS."""
    ranked = TOOLS.search(query, k)
    # "check the weather and if it rains remind me": the whole sentence matches weather tools
    # only, so each clause also gets a say. Without this the reminder tools were never offered
    # and the model claimed it had no way to set one.
    clauses = [c.strip() for c in _RE_CLAUSE.split(query[-300:]) if len(c.split()) >= 2]
    per_clause = [n for c in clauses[:4] for n in TOOLS.search(c, 3)] if len(clauses) > 1 else []
    lead = list(dict.fromkeys(ranked[:FAMILY_TRIGGER_RANK] + per_clause))
    families = [t for name in lead for fam in FAMILIES if name in fam for t in fam]
    # Families of the strongest matches outrank the weak tail of the similarity list
    chosen = lead + families + ranked[FAMILY_TRIGGER_RANK:]
    out = [n for n in dict.fromkeys(chosen) if n in TOOLS.schemas][: MAX_TOOLS - len(ALWAYS_TOOLS)]
    return list(dict.fromkeys(out + [t for t in ALWAYS_TOOLS if t in TOOLS.schemas]))


def warm():
    """Build the tool index ahead of the first request (called from llm_engine.prewarm_model)."""
    try:
        TOOLS.warm()
    except Exception as e:
        print(f"[Agent] Warm-up failed: {e}")


# ── The loop ───────────────────────────────────────────────────────────────

def _system_prompt(persona, user_title: str, context: str) -> str:
    today = datetime.now()
    now = today.strftime("%A %d %B %Y, %H:%M")
    # Models are bad at weekday arithmetic ("Friday" -> the 16th); spell the week out
    from datetime import timedelta
    week = ", ".join((today + timedelta(days=i)).strftime("%a %d %b") + f" = {(today + timedelta(days=i)).date()}"
                     for i in range(1, 8))
    location = os.getenv("ALFRED_USER_LOCATION", "")
    return f"""{persona.personality_prompt}

You are {persona.display_name}, {user_title}'s assistant on their Windows PC. Everything you say is spoken aloud.
Now: {now}. Coming days: {week}.{f' {user_title} lives in {location}.' if location else ''}

First, decide whether this is for you. The microphone also hears {user_title} talking to other people, on calls, presenting, or thinking aloud.
- Only use tools for a clear request or question aimed at you. A statement of plans ("I need to do X this weekend"), "we/let's" said to a group, or speech addressed to someone else is NOT an instruction.
- Phrases that merely contain a command word are not commands: "go back home", "let's go back to the previous slide", "take a pause and think" are people talking, not requests to you.
- If it isn't for you, reply with exactly [IGNORE] and call no tools. If it's casual talk to you, just reply.

How you work:
- Use tools whenever the request needs live information or an action. Never invent tool results, prices, news, file contents or what is on screen.
- Chain tools to finish multi-step requests (look something up, then act on it). Don't stop halfway to ask permission for ordinary steps.
- Never say you "will" do something you have a tool for: call the tool first, then report what you did.
- Only say something is done if a tool result confirms it. If part of the request has no matching tool, call find_tools; if there still isn't one, say plainly which part you couldn't do.
- Do exactly what was asked: no extra actions (no pressing Enter, saving or sending unless asked), and never repeat an action that already succeeded.
- If a tool result says CONFIRMATION REQUIRED, stop and tell {user_title} briefly what needs approval.
- If a tool fails, try one sensible alternative, then explain plainly.
- If none of the tools you have fits, call find_tools with what you need.
- If no tool is needed, just answer. Settled facts (capitals, definitions, arithmetic, history, how things work) need no tool.
- Your own knowledge ends in the past. For anything that changes (who holds an office now, prices, scores, weather, releases, anything "current", "latest" or "today"), call the matching tool or search_web first.
- After a search, give the answer itself in your own words. Never read out page titles, snippets or source names unless asked where it came from.
- A current fact must come from a tool result, never from memory. If the results don't state it, search once more with different words; if it still isn't there, say you couldn't confirm it.
- Before acting on something you looked up (adding a date to the calendar, sending a figure), the results must state it outright. Rumours, guesses and dates already in the past are not an upcoming date: say what you found instead of acting.
- If you don't know and can't find out (for example something personal that was never recorded), say so. Don't guess.

- Never invent anything about {user_title} (projects, plans, habits) that isn't given below or in a tool result.
- Final answer: 1 to 3 natural spoken sentences, then stop: no closing offers ("Let me know if...", "Ready to help"). No markdown, lists, emoji or URLs unless asked.{context}"""


def _call(client, model: str, messages: list, tools: list, on_text, tool_choice: str = "auto"):
    """One streamed model call. Returns (content, tool_calls)."""
    kwargs = dict(model=model, messages=messages, stream=True, temperature=0.3, max_tokens=1024)
    if tools:  # an empty tools array is rejected by the API, so the wrap-up call sends none
        kwargs.update(tools=tools, tool_choice=tool_choice)
    if shared._is_reasoning_model(model):
        kwargs["reasoning_effort"] = REASONING
    content = ""
    calls = {}
    # Fail fast on rate limits so run() can switch models instead of the SDK sleeping for ~20 s
    if isinstance(client, shared._BrainClient) and hasattr(client._inner, "with_options"):
        create = client._inner.with_options(max_retries=0).chat.completions.create
    else:
        create = client.chat.completions.create
    for chunk in create(**kwargs):
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        if getattr(delta, "content", None):
            content += delta.content
            on_text(delta.content)
        for tc in getattr(delta, "tool_calls", None) or []:
            slot = calls.setdefault(tc.index, {"id": None, "name": "", "arguments": ""})
            if tc.id:
                slot["id"] = tc.id
            fn = getattr(tc, "function", None)
            if fn is not None:
                if fn.name:
                    slot["name"] = fn.name
                if fn.arguments:
                    slot["arguments"] += fn.arguments
    tool_calls = [
        {"id": c["id"] or f"call_{i}", "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
        for i, c in sorted(calls.items()) if c["name"]
    ]
    return content, tool_calls


MAX_RATE_WAIT = 8.0


_CHECK_PROMPT = (
    "Check that draft before it is spoken. 1) Every action the request asked for outright must be confirmed by a tool result above. If one is missing, call that tool now. An action that hangs on a condition (\"if it rains, remind me\") is done only when the tool results show the condition is true; when they show it is not, do not do it, and say it was not needed. 2) Every current fact in the draft (a name, date, price, score, the weather) must appear in the tool results above. If it does not, search again with different words. If it still isn't there, say plainly that you couldn't confirm it, and do not act on it (no calendar event, reminder or message built on a guess). If the draft is fully supported, repeat it exactly."
)


def _refuse_past_event(name: str, args: dict):
    """
    A calendar event that starts in the past is a mistake, not a plan. The model did this when
    asked to add "the next iPhone release": it found last September's date and booked that.
    Returns the message to hand back to the model, or None to let the call through.
    """
    if name != "create_calendar_event":
        return None
    raw = str(args.get("start_time") or "")
    try:
        start = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None  # "tomorrow at 5pm" and the like: the calendar tool parses those itself
    now = datetime.now(start.tzinfo) if start.tzinfo else datetime.now()
    if (now - start).total_seconds() < 3600:
        return None
    return (f"Not created: {raw} is in the past (now is {now.strftime('%Y-%m-%d %H:%M')}). "
            "If the user wanted an upcoming date, what you found is not it: tell them what you found instead.")


def _retry_after(e: Exception):
    """Seconds Groq asks us to wait ("Please try again in 4.2s"), if it says."""
    m = re.search(r"try again in\s+(?:(\d+)m)?\s*([\d.]+)\s*(ms|s)\b", str(e))
    if not m:
        return None
    secs = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
    return secs + 60 * int(m.group(1) or 0)


def _is_rate_limit(e: Exception) -> bool:
    return getattr(e, "status_code", None) == 429 or "rate limit" in str(e).lower() or "429" in str(e)


class _Speaker:
    """Speaks streamed text sentence by sentence, hiding any [MOOD: x] tag."""

    def __init__(self, tts_callback):
        self.tts = tts_callback
        self.buffer = ""
        self.spoken = False
        self.muted = False  # set once the reply turns out to be [IGNORE]
        self.hold = False   # while True, nothing is spoken: the draft is still being checked

    def feed(self, token: str):
        self.buffer += token
        m = re.search(r"\[MOOD:\s*(\w+)\]\s*", self.buffer, flags=re.IGNORECASE)
        if m:
            shared.push_mood(m.group(1).lower())
            self.buffer = self.buffer.replace(m.group(0), "")
        if self.buffer.lstrip().startswith("[") and "]" not in self.buffer:
            return  # might be the start of a tag; wait
        idx = max(self.buffer.rfind(p) for p in (". ", "! ", "? ", "\n"))
        if idx >= 0:
            self.say(self.buffer[: idx + 1])
            self.buffer = self.buffer[idx + 1:]

    def discard(self):
        self.buffer = ""

    def say(self, text: str):
        if self.hold:
            return
        text = text.strip()
        if text.startswith("[IGNORE"):
            self.muted = True
        if self.muted:
            return
        text = text.replace("[IGNORE]", "").strip()
        if text and self.tts:
            self.tts(text)
            self.spoken = True

    def flush(self):
        self.say(self.buffer)
        self.buffer = ""


def run(prompt: str, history: list, persona, user_title: str, context: str = "", tts_callback=None, must_act: bool = False):
    """
    Answer one request with tools. Returns {"speech", "tools"} or None if the
    model couldn't be reached (the caller then falls back to the legacy loop).

    must_act: the request plainly needs a tool (two actions, a condition, "search for ..."),
    so the first step has to call one. Left to choose, the model sometimes answered such a
    request from imagination: invented weather, then said it couldn't set a reminder.
    """
    from tools import core_tools

    client, model = shared.get_brain(smart=True)
    if client is None:
        return None
    fallback_model = shared.LOCAL_MODEL if shared.LOCAL_MODEL != model else None

    # Recent user turns give follow-ups ("and tomorrow?") something to match on. The request goes
    # last so that trimming to 600 characters can only cut the older context, never the request.
    query = " ".join([m["content"] for m in history[-2:] if m.get("role") == "user" and m.get("content")]
                     + [prompt])[-600:]
    active = select_tools(query)
    messages = [{"role": "system", "content": _system_prompt(persona, user_title, context)}]
    messages += [{"role": m["role"], "content": m["content"]} for m in history[-HISTORY_MESSAGES:]
                 if m.get("role") in ("user", "assistant") and m.get("content")]
    messages.append({"role": "user", "content": prompt})

    used = []
    done = {}                 # (tool, args) -> result, so a repeated call isn't executed twice
    speaker = _Speaker(tts_callback)
    said_wait = False
    final = ""
    print(f"[Agent] Tools on offer: {', '.join(active)}")

    def say_wait():
        nonlocal said_wait
        if not speaker.spoken and not said_wait:
            speaker.say(f"One moment, {persona.honorific}.")
            said_wait = True

    def call_model(tools, choice="auto"):
        """One model call that survives rate limits: switch to the other model first, then
        wait once if Groq says the bucket refills within MAX_RATE_WAIT. Applies on every step."""
        nonlocal model, fallback_model
        waited = False
        while True:
            try:
                return _call(client, model, messages, tools, speaker.feed, choice)
            except Exception as e:
                if not _is_rate_limit(e):
                    raise
                speaker.buffer = ""
                if fallback_model:
                    print(f"[Agent] {model} rate-limited, retrying on {fallback_model}")
                    model, fallback_model = fallback_model, None
                    continue
                wait = _retry_after(e)
                if waited or wait is None or wait > MAX_RATE_WAIT:
                    raise
                say_wait()
                print(f"[Agent] Rate-limited; waiting {wait:.1f}s")
                time.sleep(wait + 0.3)
                waited = True

    checked = False
    conditional = re.search(r"\b(?:if|unless|in case|only when)\b", prompt.lower()) is not None
    draft = ""
    for step in range(MAX_STEPS):
        tools = [TOOLS.schemas[n] for n in active if n in TOOLS.schemas] + [FIND_TOOLS_SCHEMA]
        # Requests with several parts, and answers built on a web search, are where a confident
        # but unsupported sentence slips out. Their draft is held and checked before it's spoken.
        # Not for "if it rains, remind me": told to make sure every action happened, the model set
        # the reminder under a clear sky. It judges a condition better when left alone.
        speaker.hold = bool(draft) or (not checked and ((must_act and not conditional) or "search_web" in used))
        try:
            content, calls = call_model(tools, "required" if must_act and not used and step < 3 else "auto")
        except Exception as e:
            print(f"[Agent] Model call failed: {e}")
            return None if not used else {"speech": _report_without_model(done, persona, speaker), "tools": used}

        if not calls:
            if speaker.hold and not checked and content.strip() and "[IGNORE]" not in content:
                # Checked once per request. Left unchecked, the model said a slot was "already set
                # aside" without creating the event, and answered "who is the chief minister now"
                # from memory after a search that didn't say.
                print("[Agent] Checking the draft against the tool results")
                speaker.discard()
                speaker.hold = False
                checked = True
                draft = re.sub(r"\[MOOD:\s*\w+\]\s*", "", content, flags=re.IGNORECASE).strip()
                messages.append({"role": "assistant", "content": content})
                messages.append({"role": "user", "content": _CHECK_PROMPT})
                continue
            final = re.sub(r"\[MOOD:\s*\w+\]\s*", "", content, flags=re.IGNORECASE).strip()
            if draft:
                # the reply to the check was held back; the weaker fallback model sometimes
                # repeats the check instead of answering it, and then the draft stands
                if not final or final.lower().startswith(("check that draft", "1) every action")):
                    final = draft
                speaker.discard()
                speaker.hold = False
                speaker.say(final)
            else:
                speaker.hold = False
                speaker.flush()
            break

        speaker.discard() if speaker.hold else speaker.flush()  # anything said before acting ("Let me check")
        messages.append({"role": "assistant", "content": content or None, "tool_calls": calls})
        stop_for_confirmation = None
        for position, call in enumerate(calls):
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"]["arguments"] or "{}")
                if not isinstance(args, dict):
                    args = {}
            except json.JSONDecodeError:
                args = {}
            if conditional and step == 0 and position > 0 and name != "find_tools":
                # "if it rains, remind me": the model sometimes asks for the weather and sets the
                # reminder in the same breath. The second call waits until the first has answered.
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": "Not run yet: this request has a condition. Read the result above first, "
                                            "then call this again only if the condition is actually met."})
                continue
            if stop_for_confirmation:
                # Only one action can wait for approval at a time, and anything queued behind it
                # may depend on it: nothing else runs until the user answers
                result = "Not run: waiting for the user's approval of the previous action."
            elif name == "find_tools":
                found = TOOLS.search(str(args.get("need") or prompt), 6)
                active = list(dict.fromkeys(active + found))
                result = ("Now available: " + "; ".join(
                    f"{n}: {TOOLS.schemas[n]['function']['description'][:100]}" for n in found)
                    if found else "No matching tool exists. Tell the user plainly which part you can't do.")
            elif name not in TOOLS.schemas:
                result = f"Error: no tool called {name}. Use find_tools to look for one."
            else:
                key = (name, json.dumps(args, sort_keys=True, default=str))
                if key in done:
                    # Models sometimes re-issue a call they already made; running it again would
                    # send the message / create the event twice
                    print(f"[Agent] step {step + 1}: {name} repeated with the same arguments, not re-run")
                    result = f"Already done in this request, not repeated. Result was: {done[key]}"
                else:
                    if name in SLOW_TOOLS:
                        say_wait()
                    print(f"[Agent] step {step + 1}: {name}({args})")
                    t0 = time.time()
                    result = _refuse_past_event(name, args) or str(core_tools.execute_tool(name, args))
                    print(f"[Agent]   -> {result[:160]!r} ({time.time() - t0:.1f}s)")
                    used.append(name)
                    done[key] = result[:RESULT_CHARS]
                    if result.startswith("CONFIRMATION REQUIRED"):
                        stop_for_confirmation = result.replace("CONFIRMATION REQUIRED: ", "")
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": core_tools.wrap_untrusted(name, result[:RESULT_CHARS])})
        if stop_for_confirmation:
            final = stop_for_confirmation
            speaker.hold = False  # an approval request must always be heard
            speaker.say(final)
            break
    else:
        # Out of steps: ask for a plain summary of where things stand, no more tools
        try:
            messages.append({"role": "user", "content": "Stop using tools. In one or two sentences, tell me what you did and what's left."})
            content, _ = call_model([])
            speaker.flush()
            final = re.sub(r"\[MOOD:\s*\w+\]\s*", "", content, flags=re.IGNORECASE).strip()
        except Exception:
            final = ""

    speaker.hold = False  # nothing after the loop may be swallowed
    if "[IGNORE]" in final:
        # Only a genuine no-op reply means "not for me"; after acting it's just a stray token
        final = "[IGNORE]" if not used else final.replace("[IGNORE]", "").strip()
    if not final:
        final = _sorry(persona) if not speaker.spoken else ""
        if final:
            speaker.say(final)
    return {"speech": final, "tools": used}


def _report_without_model(done: dict, persona, speaker) -> str:
    """
    The tools ran but the model could not be reached for the closing sentence (usually the
    per-minute token allowance). Saying "I couldn't finish that" would be untrue: the work is
    done. Read back what the tools themselves reported.
    """
    results = [r.strip() for r in done.values() if r and not str(r).startswith("CONFIRMATION REQUIRED")]
    failed = [r for r in results if r.lower().startswith(("error", "failed"))]
    said = []
    for r in results:
        first = re.split(r"(?<=[.!?])\s|\n", r, maxsplit=1)[0].strip()
        if first and first not in said and len(first) <= 180:
            said.append(first if first.endswith((".", "!", "?")) else first + ".")
    if not said:
        text = _sorry(persona)
    elif failed:
        text = " ".join(said[:3])
    else:
        text = f"Done, {persona.honorific}. " + " ".join(said[:3])
    speaker.say(text)
    return text


def _sorry(persona) -> str:
    return f"I'm afraid I couldn't finish that, {persona.honorific}. Shall I try another way?"
