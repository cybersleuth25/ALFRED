"""
What he says when he is called.
===============================

"Good evening, Master Mihir. No calendar events are scheduled for today. The weather is..." - three times in one evening. People
don't greet each other like that. Someone who knows you says "Sir?" when you were talking a minute ago, "There you are" after a few
hours, and mentions the one thing on their mind: the meeting at four, the rain, that you were up past two.

So: how long they were gone decides how much he says, one true thing decides what it is about (each is brought up once), and a
model finds fresh words for it. That happens while he waits, so nothing is slower: the line and its audio are ready before his name is called.
What he said lately is kept in ~/.alfred/greetings.json, and none of it is said again.
"""
import difflib
import json
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import persona_engine
import plans_engine
import shared

STORE = Path.home() / ".alfred" / "greetings.json"
JUST_NOW = 6 * 60               # called again within this: "Sir?" and he listens
A_WHILE = 90 * 60               # gone longer than this: a proper greeting
KEEP = 60                       # how many of his greetings he remembers
_STALE = {"back": 45 * 60, "greeting": 90 * 60, "opened": 90 * 60}

_lock = threading.Lock()
_spoken_to_disk = []            # the question he will ask instead, if there is one: rendered already
_opened = True                  # just started, and not called yet: whoever opened him wants more than "Go on, sir"
_ready = None                   # {"at", "kind", "topic", "persona", "part", "text"}
_state = None


# ── What he remembers ──

def _load() -> dict:
    global _state
    if _state is None:
        try:
            _state = json.loads(STORE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _state = {}
        for key, empty in (("said", []), ("told", {}), ("seen", 0)):
            _state.setdefault(key, empty)
    return _state


def _save():
    s = _load()
    s["said"] = s["said"][-KEEP:]
    week_ago = time.time() - 7 * 86400
    s["told"] = {k: at for k, at in s["told"].items() if at > week_ago}
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        part = STORE.with_suffix(".tmp")
        part.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
        os.replace(part, STORE)
    except OSError as e:
        print(f"[Greeting] Couldn't save: {e}")


def _last_seen() -> float:
    import llm_engine
    return max(_load()["seen"], getattr(llm_engine, "_last_reply_at", 0) or 0)


def seen():
    """They are here and talking: the next greeting counts from now."""
    with _lock:
        _load()["seen"] = time.time()
        _save()


def gone_a_while() -> bool:
    """Not in the middle of something with him: a good moment to ask how a thing went."""
    return time.time() - _last_seen() >= JUST_NOW


# ── How much, and about what ──

def _part(now: datetime) -> str:
    h = now.hour
    return "the small hours" if h < 5 else "morning" if h < 12 else "afternoon" if h < 17 else "evening" if h < 22 else "late evening"


def kind_for(gap: float) -> str:
    if os.getenv("ALFRED_WAKE_GREETING", "short").strip().lower() == "full":
        return "greeting"
    if _opened and gap < A_WHILE:
        return "opened"
    return "again" if gap < JUST_NOW else "back" if gap < A_WHILE else "greeting"


def _day(now: datetime) -> str:
    """The day as people live it: two in the morning still belongs to yesterday."""
    return (now - timedelta(hours=4)).strftime("%Y-%m-%d")


def _topics(now: datetime, last: float, kind: str):
    """What could be on his mind, most pressing first: (key, ways to say it). Only true things, each with a key so it
    is said once. Looks at calendar and weather, so never call it while someone waits."""
    day, clock = _day(now), now.hour + now.minute / 60
    before = datetime.fromtimestamp(last) if last else None
    first_today = before is None or _day(before) != day
    try:
        from tools import calendar_tools
        hours = 12 if first_today else 3
        events = [(f"event {e['id']}", e["summary"], e["start"].astimezone().replace(tzinfo=None)) for e in calendar_tools.list_upcoming_events(hours=hours)]
        # What they told him and didn't want in the calendar: he said he would remember
        told = [(f"plan {p['id']}", p["what"], p["start"] if p["timed"] else None) for p in plans_engine.coming(now, hours, unwritten=True)
                if p["start"].date() == now.date() or p["timed"]]
        for key, what, start in sorted((e for e in events + told if not e[2] or e[2] > now), key=lambda e: e[2] or now)[:1]:
            hello = "Morning, {sir}" if first_today and clock < 12 else "{sir}"
            if start:
                yield f"{key} {day}", (
                    f"{hello}. {plans_engine.have(what, f'at {_clock(start)}')}.", f"There you are, {{sir}}. {plans_engine.have(what, f'at {_clock(start)}')}, in case it slipped your mind.")
            elif first_today:
                yield f"{key} {day}", (f"{hello}. {plans_engine.have(what, 'today')}, I believe.", f"There you are, {{sir}}. {plans_engine.have(what, 'today')}, in case it slipped your mind.")
    except Exception as e:
        print(f"[Greeting] Calendar: {type(e).__name__}")
    try:
        from tools import coding_jobs
        job = coding_jobs._pick(0, "done")
        if job and Path(job["copy"]).is_dir() and time.time() - (job.get("ended") or 0) < 2 * 86400:
            yield f"job {job['number']} {job.get('ended')}", (
                f"{job['name']} is finished, {{sir}}. It's waiting for you to have a look.", f"Good timing, {{sir}}. {job['name']} is ready when you are.")
    except Exception as e:
        print(f"[Greeting] Jobs: {type(e).__name__}")
    ahead = plans_engine.coming(now, 40)
    for p in (p for p in ahead if p["kind"] == "birthday" and p["start"].date() == now.date()):
        whose = re.sub(r"^(.+?)(?:'s)?\s+birthday\W*$", r"\1's birthday", p["what"].strip(), flags=re.IGNORECASE)
        yield f"birthday {p['id']}", (f"It's {whose} today, {{sir}}. Have you sent your wishes?", f"{whose} is today, {{sir}}, in case it slipped your mind.")
    for p in (p for p in ahead if clock >= 17 and p["kind"] in ("exam", "interview", "show") and p["start"].date() == (now + timedelta(days=1)).date()):
        yield f"tomorrow {p['id']}", (
            f"{plans_engine.have(p['what'], 'tomorrow')}, {{sir}}. How is the preparation coming?", f"{{sir}}. Ready for {plans_engine.yours(p)} tomorrow?")
    if kind == "back":
        return              # gone for half an hour: only news is worth more than "Yes, sir?"
    if before and first_today and now - before > timedelta(days=2):
        yield f"away {day}", (
            "It's been a few days, {sir}. I'm glad to hear your voice.", "There you are, {sir}. The place has been too quiet.")
    if before and first_today and clock < 14 and before.hour < 4 and now - before < timedelta(hours=14):
        yield f"late night {day}", (
            "Morning, {sir}. You were up rather late. Did you get any sleep?", "You had a short night, {sir}. How are you feeling?")
    if clock >= 23.5 or clock < 4:
        yield f"late {day}", (
            "Still up, {sir}?", "It's getting late, {sir}. Can't sleep, or won't?", "Burning the midnight oil again, {sir}?")
    if first_today and 5 <= clock < 12:
        yield f"morning {day}", (
            "Morning, {sir}. Did you sleep well?", "Ah, you're up. Good morning, {sir}.", "Morning, {sir}. Have you had something to eat?")
    try:
        import briefing_engine
        sky = briefing_engine._get_weather_data() if 5 <= clock < 21 else {}
        if int(sky.get("rain_chance") or 0) >= 70 or re.search(r"rain|storm|shower", str(sky.get("description", "")), re.IGNORECASE):
            yield f"rain {day}", (
                "Take an umbrella if you're going out, {sir}. It looks like rain.", "Rain about, {sir}. A good day to stay in.")
    except Exception as e:
        print(f"[Greeting] Weather: {type(e).__name__}")
    for name, start, end in (("lunch", 13, 14.75), ("dinner", 20.25, 22)):
        if start <= clock < end:
            yield f"{name} {day}", (
                f"Have you had {name} yet, {{sir}}?", f"There you are, {{sir}}. I hope you've stopped for {name}.")
    try:
        from tools import coding_jobs, folders
        mine = [p for p in folders.projects().values() if p != folders.JARVIS_ROOT and not re.match("new folder", p.name, re.IGNORECASE)]
        latest = max(mine, key=folders.last_worked_on)
        if time.time() - folders.last_worked_on(latest) < 10 * 3600:
            name = coding_jobs.called(latest)
            yield f"project {name} {day}", (
                f"How is {name} coming along, {{sir}}?", f"There you are, {{sir}}. Is {name} behaving itself?")
    except Exception as e:
        print(f"[Greeting] Projects: {type(e).__name__}")
    if first_today and clock >= 17:
        yield f"evening {day}", (
            "Evening, {sir}. Long day?", "There you are, {sir}. Has it been a long day?")


_PLAIN = {
    "back": ("What is it, {sir}?", "Back again, {sir}?", "Go ahead, {sir}.", "Yes, {sir}? What do you need?", "I'm all ears, {sir}.", "Still here, {sir}.",
             "What can I do, {sir}?", "Here, {sir}. What's on your mind?"),
    "opened": ("Here I am, {sir}. Where were we?", "Right, {sir}. What's first?", "All yours, {sir}. What are we doing?", "Hello again, {sir}. What shall we get into?", "I'm up, {sir}. What do you need?",
               "Good to be back, {sir}. What did I miss?", "Yes, {sir}, I'm with you. How are things?", "Hello, {sir}. How are you getting on?"),
    "greeting": ("There you are, {sir}.", "Ah, there you are, {sir}. How are you getting on?", "Hello, {sir}. Everything all right?", "Yes, {sir}. It's good to have you back.", "{sir}. How has it been going?",
                 "Hello, {sir}. You've been a while. All well, I hope?", "And how are we doing, {sir}?", "Good to hear you, {sir}.", "Ah, {sir}. I was wondering when you'd turn up.", "Hello again, {sir}. What have I missed?",
                 "Back with us, {sir}. How are things?", "It's been quiet without you, {sir}.", "There you are, {sir}. All well?"),
}


def _clock(at: datetime) -> str:
    hour = at.strftime("%I").lstrip("0")
    return f"{hour}:{at.strftime('%M')}" if at.minute else {"0": "midnight", "12": "noon"}.get(str(at.hour), f"{hour} o'clock")


# ── Putting it in words ──

_PROMPT = """You write what an old family butler, in the manner of Alfred Pennyworth, says when the young man he helped bring up calls his name. Warm, dry, unhurried, plain spoken British English with contractions.

The thought to say, already worded once:
"{thought}"
Write it in five other ways, each as short or shorter, each beginning differently, as real people talk. Keep exactly its meaning: the same facts and the same question if it has one, and nothing added. Do not mention anything it does not mention (no tea, no walk, no how they look or seem, nothing you did or prepared). Kind, never sarcastic or scolding. "{sir}" once in each. No exclamation marks, no metaphors.
He said these lately, so none may resemble them:
{said}
Return JSON: {{"lines": ["...", "...", "...", "...", "..."]}}"""
_RE_STIFF = re.compile(r"\b(?:assist|assistance|at your service|how (?:may|can) i help|ready to help|welcome back|scheduled|briefing|online|operational|systems?|status|progress|updates?|report|as an ai|degrees|celsius|master|tea|coffee|kettle|walk|(?:look|seem|sound|appear)(?:ing|s)? (?:rather |quite |a bit |very )?(?:tired|exhausted|rushed|weary|worn|pale)|took your time|about time|young|lad|dear|old chap|gone and|do tell|pray|shall we|awaits?|graced?)\b|[!*\"\n\[\]{}:;]|\u2014.*\u2014", re.IGNORECASE)


def _alike(one: str, other: str) -> bool:
    a, b = (re.sub(r"[^a-z ]", "", t.lower()) for t in (one, other))
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() > 0.8


def _unfit(line: str, facts: str, words: int, said: list) -> str:
    """Why a line won't do, "" if it will."""
    if not 1 <= len(line.split()) <= words:
        return "length"
    if _RE_STIFF.search(re.sub(r"\b\d{1,2}:\d{2}\b", "", line)):
        return "stiff"
    if set(re.findall(r"\d+", line)) - set(re.findall(r"\d+", facts)):
        return "a number of its own"
    if any(_alike(line, s) for s in said[-25:]):
        return "said before"
    opening = " ".join(re.findall(r"[a-z']+", line.lower())[:3])
    if any(" ".join(re.findall(r"[a-z']+", s.lower())[:3]) == opening for s in said[-6:]):
        return "same opening"
    return ""


def _strays(line: str, thought: str) -> bool:
    """Names and longer words that the thought doesn't have: one is another way to say it, several are another story."""
    known = thought.lower()
    names = [w for w in re.findall(r"(?<![.?!] )(?<!^)\b[A-Z][a-z]+", line) if w.lower() not in known]
    missing = [w for w in re.findall(r"(?<![.?!] )(?<!^)\b[A-Z][A-Za-z-]+", thought) if w.lower() not in line.lower()]
    return bool(names or missing or ("?" in line) != ("?" in thought))


def _write(persona, thought: str, said: list) -> str:
    """The thought in fresh words, or "" if no model is free or none of it sounds like a person."""
    import brain_pool
    ask = _PROMPT.format(thought=thought, sir=persona.honorific, said="\n".join(f"- {s}" for s in said[-12:]) or "- (nothing yet)")
    client, model = shared.get_brain(smart=True)
    # Not the best one: it has a hundred requests a day, and those are for answers. Nor the small backup: "Got you, sir." His own lines are better than that
    for c, name in [p for p in brain_pool.candidates(client, model) if p[1] != model and "lite" not in p[1]] or [(client, model)]:
        try:
            res = shared.without_retries(c).chat.completions.create(model=name, temperature=0.9, max_tokens=900, timeout=15, response_format={"type": "json_object"},
                                                                    messages=[{"role": "user", "content": ask}])
            lines = [" ".join(str(x).split()).strip("\"' ").replace("\u2019", "'").replace("\u2011", "-") for x in json.loads(res.choices[0].message.content or "{}").get("lines", [])]
        except Exception as e:
            print(f"[Greeting] {name}: {type(e).__name__}")
            continue
        good = [x for x in lines if not _unfit(x, thought, len(thought.split()) + 3, said) and not _strays(x, thought)]
        if good:
            return random.choice(good)
        print(f"[Greeting] None of these: {lines}")
    return ""


def _pick(lines, said: list, sir: str) -> str:
    lines = [t.format(sir=sir) for t in lines]
    lines = [t[:1].upper() + t[1:] for t in lines]
    fresh = [t for t in lines if not any(_alike(t, s) for s in said[-25:])]
    # All used up: the one said longest ago
    return random.choice(fresh) if fresh else min(lines, key=lambda t: max((i for i, s in enumerate(said) if _alike(t, s)), default=-1))


def _compose(persona, kind: str, now: datetime = None) -> dict:
    now = now or datetime.now()
    s = _load()
    topic, lines = "", _PLAIN[kind]
    for key, says in _topics(now, _last_seen(), kind):
        if key not in s["told"]:
            topic, lines = key, says
            break
    text = _pick(lines, s["said"], persona.honorific)
    if topic or kind in ("greeting", "opened"):
        text = _write(persona, text, s["said"]) or text
    return {"at": time.time(), "kind": kind, "topic": topic, "persona": persona.name, "part": _part(now), "text": text}


def _good(made, kind: str, persona) -> bool:
    return bool(made and made["kind"] == kind and made["persona"] == persona.name and made["part"] == _part(datetime.now())
                and time.time() - made["at"] < _STALE[kind])


def get_ready():
    """Have the next greeting written and spoken to disk, if it isn't. Slow (network): from a background thread only."""
    global _ready
    persona = persona_engine.get_active_persona()
    question = plans_engine.question(persona.honorific, called=True)
    if question and question["line"] not in _spoken_to_disk:
        import voice_engine
        voice_engine.prepare(question["line"])
        _spoken_to_disk[:] = [question["line"]]
    # What it will be if they call in a minute or so, not what it would be this second
    kind = kind_for(time.time() - _last_seen() + 60)
    if kind == "again" or _good(_ready, kind, persona):
        return
    made = _compose(persona, kind)
    import voice_engine
    voice_engine.prepare(made["text"])
    with _lock:
        _ready = made
    print(f"[Greeting] Ready: {made['text']}")


def _wait_and_prepare():
    while True:
        try:
            if not shared.alfred_awake:
                get_ready()
        except Exception as e:
            print(f"[Greeting] {type(e).__name__}: {e}")
        time.sleep(30)


def start():
    threading.Thread(target=_wait_and_prepare, daemon=True, name="Greetings").start()


def greet(properly: bool = False) -> str:
    """What to say now that his name was called. Returns at once. properly: they said "wake up" or "greet me", so a word won't do."""
    global _ready, _opened
    import voice_engine
    persona = persona_engine.get_active_persona()
    kind = kind_for(time.time() - _last_seen())
    if properly and kind in ("again", "back"):
        kind = "opened"
    _opened = False
    with _lock:
        s = _load()
        made, topic = None, ""
        if kind == "again":
            text = voice_engine.wake_ack(persona.name)
        elif _good(_ready, kind, persona):
            made, _ready = _ready, None
            text, topic = made["text"], made["topic"]
        else:
            text = _pick(_PLAIN[kind], s["said"], persona.honorific)
        if topic:
            s["told"][topic] = time.time()
        if kind != "again":
            s["said"].append(text)
        s["seen"] = time.time()
        _save()
    return text
