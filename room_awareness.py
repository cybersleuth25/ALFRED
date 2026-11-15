"""
Room Awareness: Alfred notices who comes and goes, and remembers it.
====================================================================

security_engine hands every face check (~every 3 s) to observe(). From that:

  * arrivals are confirmed after two sightings in a row (no flicker greetings)
  * when someone joins the owner, Alfred may say one short line about it:
    "I see your brother has joined us, sir." or, for a face he doesn't know,
    a polite nudge to be introduced
  * "Alfred, this is my friend Kabir" (llm_engine route) turns the unfamiliar
    face into a remembered person via people_engine
  * arrivals, departures and occasional scene descriptions go into semantic
    memory (category "visual_memory") and into context_summary(), which is
    injected into every LLM prompt so Alfred can answer "who was here earlier?"

Scene descriptions send a downscaled webcam frame to Gemini. Turn that off with
ALFRED_SCENE_VISION=false; turn the spoken comments off with ALFRED_ROOM_COMMENTS=false.
"""

import os
import threading
import time
from collections import deque
from datetime import datetime

import cv2

import shared
import people_engine

USER_NAME = os.getenv("ALFRED_USER_NAME", "User")

CONFIRM_SIGHTINGS = 2          # consecutive checks before an arrival counts
LEAVE_AFTER_SECONDS = 90       # unseen this long and they've left
KNOWN_REGREET_SECONDS = 3 * 3600
GLOBAL_COMMENT_COOLDOWN = 60
SCENE_INTERVAL_SECONDS = int(os.getenv("ALFRED_SCENE_INTERVAL", "900"))
INTRO_WINDOW_SECONDS = 15 * 60 # how long "this is my friend X" can still attach to a guest


def _enabled(var: str, default: str = "true") -> bool:
    return os.getenv(var, default).strip().lower() in ("1", "true", "yes", "on")


_lock = threading.RLock()
_present = {}                  # key -> {"kind","name","relation","first_seen","last_seen","hits","confirmed"}
_last_greeted = {}             # key -> ts
_last_comment_at = 0.0
_last_scene_at = 0.0
_last_scene_text = ""
_observations = deque(maxlen=30)   # (ts, text)
_pending_intro = None          # {"key", "at"} most recent unfamiliar face the owner hasn't introduced
_reacting = threading.Event()  # one reaction (Gemini + LLM + TTS) in flight at a time
_latest_frame = None


# ── Public API ─────────────────────────────────────────────────────────────

def observe(frame, identities: list):
    """Called by security_engine after each face check. identities: people_engine.identify() results."""
    global _latest_frame
    now = time.time()
    arrivals = []
    departures = []
    with _lock:
        _latest_frame = frame
        seen_keys = set()
        owner_in_frame = any(i["kind"] == "owner" for i in identities)
        for ident in identities:
            key = ident["key"]
            seen_keys.add(key)
            p = _present.get(key)
            if p is None:
                p = _present[key] = {
                    "kind": ident["kind"], "name": ident.get("name"), "relation": ident.get("relation", ""),
                    "first_seen": now, "last_seen": now, "hits": 0, "confirmed": False, "with_owner": False,
                }
            p["last_seen"] = now
            p["hits"] += 1
            if owner_in_frame:
                p["with_owner"] = True
            if not p["confirmed"] and p["hits"] >= CONFIRM_SIGHTINGS:
                p["confirmed"] = True
                arrivals.append((key, dict(p)))

        # Sightings that never confirmed are reset when missed, so a passing blur doesn't count
        for key, p in list(_present.items()):
            if key not in seen_keys and not p["confirmed"]:
                p["hits"] = 0
            if now - p["last_seen"] > LEAVE_AFTER_SECONDS:
                if p["confirmed"]:
                    departures.append((key, p))
                del _present[key]

    for key, p in departures:
        _on_departure(key, p, now)
    if arrivals:
        _on_arrivals(arrivals, frame, now)
    else:
        _maybe_sample_scene(frame, now)


def context_summary() -> str:
    """Who is in the room and what Alfred noticed recently, for the LLM system prompt."""
    now = time.time()
    with _lock:
        people = [p for p in _present.values() if p["confirmed"] and (p["kind"] != "guest" or _is_real_guest(p))]
        obs = list(_observations)[-6:]
        scene = _last_scene_text
    if not people and not obs:
        return ""
    lines = []
    if people:
        parts = []
        for p in people:
            mins = int((now - p["first_seen"]) / 60)
            since = "just now" if mins < 1 else f"for {mins} min"
            parts.append(f"{_describe(p, third_person=True)} ({since})")
        lines.append("IN THE ROOM RIGHT NOW (via webcam): " + "; ".join(parts) + ".")
        if scene:
            lines.append(f"LATEST SCENE: {scene}")
    if obs:
        lines.append("RECENTLY NOTICED:")
        lines.extend(f"  - [{datetime.fromtimestamp(ts).strftime('%H:%M')}] {text}" for ts, text in obs)
    lines.append(
        "Use this naturally when relevant (e.g. greet a guest, mention who stopped by). "
        "Never claim to see something that isn't listed here."
    )
    return "\n" + "\n".join(lines)


def introduce(name: str, relation: str = ""):
    """
    The owner said who the unfamiliar person is. Returns the spoken reply, or
    None when there's nobody unintroduced to attach the name to.
    """
    global _pending_intro
    now = time.time()
    # Enrolling makes the sentry stop photographing that face, so only the owner may do it.
    # A voice alone isn't proof: the owner's face has to be in view too.
    if not _owner_present():
        print("[Room] Introduction refused: the owner isn't in view.")
        return None
    with _lock:
        key = None
        if _pending_intro and now - _pending_intro["at"] < INTRO_WINDOW_SECONDS:
            key = _pending_intro["key"]
        if key is None:
            # Fall back to the newest unfamiliar face still in the room
            guests = [(k, p) for k, p in _present.items() if _is_real_guest(p)]
            if guests:
                key = max(guests, key=lambda kp: kp[1]["first_seen"])[0]
        if key is None:
            return None
        if not people_engine.enroll_guest(key, name, relation):
            return None
        _pending_intro = None
        p = _present.pop(key, None)
        if p:
            # Re-key them so they show up by name straight away
            p.update(kind="known", name=name.strip().title(), relation=relation)
            new_key = f"person:{name.strip().lower()}"
            _present[new_key] = p
            _last_greeted[new_key] = now
    _remember(f"{USER_NAME} introduced {name.title()}" + (f", {USER_NAME}'s {relation}" if relation else "") + ".", now)
    return _intro_reply(name.strip().title(), relation)


def others_present() -> list:
    """Everyone in view besides the owner: ["Rohan (Mihir's brother)", "an unfamiliar person"]."""
    with _lock:
        return [_describe(p, third_person=True) for p in _present.values()
                if p["confirmed"] and p["kind"] != "owner" and (p["kind"] != "guest" or _is_real_guest(p))]


def has_unintroduced_guest() -> bool:
    now = time.time()
    with _lock:
        if _pending_intro and now - _pending_intro["at"] < INTRO_WINDOW_SECONDS:
            return True
        return any(_is_real_guest(p) for p in _present.values())


# ── Internals ──────────────────────────────────────────────────────────────

def _is_real_guest(p: dict) -> bool:
    """
    An unfamiliar face only counts as a visitor once it has shared a frame with the owner.
    A lone face that fails to match is very often the owner at a bad angle or in bad light;
    greeting that as "company", or saving it under a friend's name, would be inventing a guest.
    """
    return p["kind"] == "guest" and p["confirmed"] and p.get("with_owner", False)


def _similar(a: str, b: str) -> bool:
    """Two scene descriptions that say much the same thing (shared-word ratio)."""
    import re
    wa, wb = set(re.findall(r"[a-z0-9']+", a.lower())), set(re.findall(r"[a-z0-9']+", b.lower()))
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.6


def _describe(p: dict, third_person: bool = False) -> str:
    if p["kind"] == "owner":
        return USER_NAME if third_person else "you"
    if p["kind"] == "known":
        rel = p.get("relation") or ""
        if rel:
            return f"{p['name']} ({USER_NAME}'s {rel})"
        return p["name"]
    return "an unfamiliar person"


def _remember(text: str, ts: float, store: bool = True):
    with _lock:
        _observations.append((ts, text))
    if not store:
        return

    def _store():
        try:
            import memory_engine
            stamp = datetime.fromtimestamp(ts).strftime("%A %d %B %Y, %H:%M")
            memory_engine.store_memory(f"[{stamp}] {text}", category="visual_memory")
        except Exception as e:
            print(f"[Room] Could not store observation: {e}")

    threading.Thread(target=_store, daemon=True, name="RoomMemory").start()


def _owner_present() -> bool:
    with _lock:
        return any(p["kind"] == "owner" and p["confirmed"] for p in _present.values())


def _on_departure(key: str, p: dict, now: float):
    mins = max(1, int((p["last_seen"] - p["first_seen"]) / 60))
    if p["kind"] == "owner":
        return  # context_engine already handles the owner stepping away
    if p["kind"] == "guest" and not _is_real_guest(p):
        return  # never counted as a visitor, so there is no visit to record
    who = _describe(p, third_person=True)
    _remember(f"{who[0].upper()}{who[1:]} left after about {mins} min.", now, store=p["kind"] == "known")


def _on_arrivals(arrivals: list, frame, now: float):
    global _pending_intro
    newcomers = []
    for key, p in arrivals:
        if p["kind"] == "owner":
            continue
        if p["kind"] == "known":
            people_engine.note_seen(key)
            _remember(f"{_describe(p, third_person=True)} came into the room.", now)
        else:
            if not _is_real_guest(p):
                continue  # never seen next to the owner: probably the owner, badly matched
            _remember("An unfamiliar person came into the room.", now, store=False)
            with _lock:
                _pending_intro = {"key": key, "at": now}
        newcomers.append((key, p))
    if not newcomers:
        return

    with _lock:
        due = [
            (k, p) for k, p in newcomers
            if (p["kind"] == "guest" and k not in _last_greeted)
            or (p["kind"] == "known" and now - _last_greeted.get(k, 0) > KNOWN_REGREET_SECONDS)
        ]
    if not due or not _should_comment(now):
        return
    if _reacting.is_set():
        return
    _reacting.set()
    threading.Thread(target=_react, args=(due, frame.copy(), now), daemon=True, name="RoomReact").start()


def _should_comment(now: float) -> bool:
    if not _enabled("ALFRED_ROOM_COMMENTS"):
        return False
    if getattr(shared, "alfred_halted", False):
        return False
    if now - _last_comment_at < GLOBAL_COMMENT_COOLDOWN:
        return False
    # Only greet when the owner is here; a stranger alone at the desk is sentry business
    if not _owner_present():
        return False
    # Don't break focus blocks or talk over a recording
    if getattr(shared, "omega_active", False):
        return False
    try:
        from tools import developer_tools
        if getattr(developer_tools, "_meeting_recording", False):
            return False
    except Exception:
        pass
    return True


def _react(due: list, frame, now: float):
    global _last_comment_at, _last_scene_text, _last_scene_at
    try:
        scene = _describe_scene(frame) if _enabled("ALFRED_SCENE_VISION") else ""
        if scene:
            with _lock:
                _last_scene_text, _last_scene_at = scene, now
        line = _compose_comment(due, scene)
        if not line:
            return
        # Wait (briefly) for Alfred to finish whatever he's saying
        try:
            import voice_engine
            deadline = time.time() + 20
            # ...or thinking: a greeting must not land on top of the reply he's about to give
            while (voice_engine.is_speaking() or getattr(shared, "current_state", "") == "processing") \
                    and time.time() < deadline:
                time.sleep(0.5)
        except Exception:
            pass
        if getattr(shared, "alfred_halted", False):
            return
        import persona_engine
        persona = persona_engine.get_active_persona()
        with _lock:
            for k, _p in due:
                _last_greeted[k] = time.time()
            _last_comment_at = time.time()
        shared.safe_speak(line, author=persona.display_name)
        if scene:
            names = ", ".join(_describe(p, third_person=True) for _k, p in due)
            _remember(f"When {names} arrived: {scene}", now)
    except Exception as e:
        print(f"[Room] Reaction failed: {e}")
    finally:
        _reacting.clear()


def _jpeg(frame, max_side: int = 640) -> bytes:
    h, w = frame.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes() if ok else b""


def _describe_scene(frame) -> str:
    """One or two plain sentences about what's happening in the frame (Gemini Flash, ~1-2 s)."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return ""
    data = _jpeg(frame)
    if not data:
        return ""
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        cfg = types.GenerateContentConfig(
            temperature=0.2,
            max_output_tokens=120,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
            system_instruction=(
                "You describe webcam frames for a home assistant. Be factual and brief. "
                "Never guess anyone's identity, age, ethnicity or relationships."
            ),
        )
        resp = client.models.generate_content(
            model=os.getenv("ALFRED_SCENE_MODEL", "gemini-2.5-flash"),
            contents=[
                types.Part.from_bytes(data=data, mime_type="image/jpeg"),
                "In at most two short sentences: how many people are visible, what are they doing, "
                "and anything notable (something they're holding, food, a gift, packing, celebrating). No preamble.",
            ],
            config=cfg,
        )
        return (resp.text or "").strip().replace("\n", " ")
    except Exception as e:
        print(f"[Room] Scene description failed: {e}")
        return ""


def _compose_comment(due: list, scene: str) -> str:
    """One natural spoken line in the active persona's voice."""
    import persona_engine
    persona = persona_engine.get_active_persona()
    title = persona.get_title(USER_NAME)
    known = [p for _k, p in due if p["kind"] == "known"]
    guests = [p for _k, p in due if p["kind"] == "guest"]

    facts = []
    for p in known:
        rel = f", {title}'s {p['relation']}" if p.get("relation") else ""
        info = people_engine.get_person(p["name"]) or {}
        visits = int(info.get("times_seen", 1))
        facts.append(f"{p['name']}{rel} just came in (you've seen them {visits} time{'s' if visits != 1 else ''}).")
    if guests:
        n = len(guests)
        facts.append(f"{n} person{'s' if n > 1 else ''} you don't recognise came in with {title}.")
    if scene:
        facts.append(f"What the camera shows: {scene}")
    activity = getattr(shared, "context_current_activity", "")
    if activity and activity != "idle":
        facts.append(f"{title} has been {activity}.")
    facts.append(f"Time: {datetime.now().strftime('%A %H:%M')}.")

    rules = (
        "Say ONE short line (max 25 words) out loud, in character, to acknowledge who just arrived. "
        "Speak to the owner, and you may greet a known visitor by name. "
        "If someone is unfamiliar, note it warmly and invite an introduction "
        "(e.g. 'I don't believe we've met. Won't you introduce me, sir?'). "
        "If the scene shows something notable (a gift, food, a celebration), you may mention it lightly. "
        "Don't mention cameras, face recognition or 'detecting'. Don't invent details beyond the facts. "
        "Output only the line, no quotes, no mood tags."
    )
    try:
        client, model = shared.get_brain(smart=True)
        if client is None:
            raise RuntimeError("no LLM client")
        res = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": f"{persona.personality_prompt}\n\n{rules}"},
                {"role": "user", "content": "\n".join(facts)},
            ],
            temperature=0.7,
            max_tokens=200,
        )
        line = (res.choices[0].message.content or "").strip().strip('"')
        import re
        line = re.sub(r"\[MOOD:\s*\w+\]\s*", "", line, flags=re.IGNORECASE).strip()
        if line:
            return line
    except Exception as e:
        print(f"[Room] Comment generation failed, using a template: {e}")

    h = persona.honorific
    if known and not guests:
        p = known[0]
        return f"Ah, {p['name']}. Good to see you." if not p.get("relation") else f"I see your {p['relation']} has joined us, {h}."
    if guests and not known:
        return f"I see you've brought company, {h}. I don't believe we've been introduced."
    return f"Quite the gathering, {h}. Do introduce me to your guest."


def _intro_reply(name: str, relation: str) -> str:
    import persona_engine
    persona = persona_engine.get_active_persona()
    if persona.name == "friday":
        return f"Hey {name}, nice to meet you. I'll remember you."
    if persona.name == "jarvis":
        return f"Hello, {name}. A pleasure. I'll recognise you from now on."
    rel = f" Any {relation} of {persona.get_title(USER_NAME)}'s is most welcome." if relation else ""
    return f"Delighted to make your acquaintance, {name}.{rel} I shan't forget you."


def _maybe_sample_scene(frame, now: float):
    """Every SCENE_INTERVAL while the owner is here, note what's going on (no speech)."""
    if not _enabled("ALFRED_SCENE_VISION") or SCENE_INTERVAL_SECONDS <= 0:
        return
    if getattr(shared, "alfred_halted", False) or not _owner_present():
        return
    with _lock:
        if now - _last_scene_at < SCENE_INTERVAL_SECONDS or _reacting.is_set():
            return
    _reacting.set()
    frame = frame.copy()  # the capture loop reuses its buffer while Gemini is still reading this one

    def _run():
        global _last_scene_at, _last_scene_text
        try:
            scene = _describe_scene(frame)
            with _lock:
                _last_scene_at = time.time()
                # Gemini words the same scene differently every time; only a real change is
                # worth a new long-term memory, or "sitting at the desk" gets stored 4x an hour
                changed = bool(scene) and not _similar(scene, _last_scene_text)
                if scene:
                    _last_scene_text = scene
            if changed:
                _remember(scene, now)
        finally:
            _reacting.clear()

    threading.Thread(target=_run, daemon=True, name="RoomScene").start()
