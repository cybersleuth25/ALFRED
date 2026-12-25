"""
Proactive Engine: Alfred speaks up without being asked.
=======================================================

Every TICK seconds it looks at a few signals and decides whether anything is
worth interrupting for:

  * calendar  - an event starts within ALFRED_MEETING_LEAD minutes (urgent)
  * email     - new unread mail the fast model judges important (normal);
                the backlog that was already unread at boot is never announced
  * plans     - a test, an interview or the like is over, or the evening has come: he asks how it
                went (see plans_engine), once, and only when they are alone at the desk and unoccupied
  * sign-in   - Google is about to end the calendar sign-in, or has ended it (normal, once a day)

What happens to an alert:

  * owner at the desk  -> one short spoken line in the persona's voice
  * owner away         -> Telegram message (urgent and important mail only)

and when Alfred stays quiet:

  * muted, already talking, or recording a meeting -> wait (urgent) or drop (normal)
  * focus mode or quiet hours (ALFRED_QUIET_HOURS, default 23-7) -> urgent only
  * at most one normal-priority interruption every NORMAL_COOLDOWN seconds
  * the same thing is never announced twice

The existing context_engine keeps handling breaks, "you seem stuck" and welcome-backs.
Turn all of this off with ALFRED_PROACTIVE=false.
"""

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import shared

TICK = 30
CALENDAR_POLL = 300
EMAIL_POLL = 300
MEETING_LEAD_MIN = int(os.getenv("ALFRED_MEETING_LEAD", "10"))
NORMAL_COOLDOWN = 240
WAIT_FOR_SILENCE = 45  # seconds an urgent alert waits for Alfred to stop talking
USER_NAME = os.getenv("ALFRED_USER_NAME", "User")

_running = False
_thread = None
_lock = threading.Lock()
_announced = set()            # keys already delivered (or deliberately skipped)
_events = []                  # cached upcoming calendar events
_events_at = 0.0
_email_baseline = None        # unread UIDs at boot; never announced
_email_high_uid = 0           # newest UID seen so far; only mail above it is new
_email_seen = set()
_email_at = 0.0
_mail_pending = {}            # key -> (alert, queued_at): important mail not yet delivered
_last_normal_at = 0.0
_spoke_at = 0.0               # when the last alert was spoken aloud
MAIL_ALERT_TTL = 3600         # an undelivered mail alert is dropped after this long


def _enabled() -> bool:
    return os.getenv("ALFRED_PROACTIVE", "true").strip().lower() in ("1", "true", "yes", "on")


def _quiet_hours(now: datetime) -> bool:
    spec = os.getenv("ALFRED_QUIET_HOURS", "23-7")
    try:
        start, end = (int(x) for x in spec.split("-"))
    except ValueError:
        return False
    h = now.hour
    return (start <= h or h < end) if start > end else (start <= h < end)


def _owner_present() -> bool:
    if getattr(shared, "face_present", False):
        return True
    return getattr(shared, "context_presence", "unknown") == "present"


def _busy() -> bool:
    """Something is already happening that an interruption would trample."""
    try:
        import voice_engine
        if voice_engine.is_speaking():
            return True
    except Exception:
        pass
    if getattr(shared, "current_state", "idle") in ("listening", "processing", "speaking"):
        return True
    try:
        from tools import developer_tools
        if getattr(developer_tools, "_meeting_recording", False):
            return True
    except Exception:
        pass
    return False


# ── Signals ────────────────────────────────────────────────────────────────

def _calendar_alerts(now_ts: float) -> list:
    global _events, _events_at
    if now_ts - _events_at >= CALENDAR_POLL:
        try:
            from tools import calendar_tools
            events = calendar_tools.list_upcoming_events(hours=3)
            if events or not calendar_tools.unreachable():      # no internet for a moment doesn't mean no meetings
                _events = events
        except Exception as e:
            print(f"[Proactive] Calendar poll failed: {e}")
        _events_at = now_ts
    alerts = []
    now = datetime.now(timezone.utc)
    for ev in _events:
        mins = (ev["start"] - now).total_seconds() / 60
        key = f"cal:{ev['id']}:{ev['start'].isoformat()}"
        if 0 < mins <= MEETING_LEAD_MIN and key not in _announced:
            where = " on Google Meet" if ev.get("meet") else (f" at {ev['location']}" if ev.get("location") else "")
            alerts.append({
                "key": key, "urgent": True, "kind": "calendar",
                "facts": f"'{ev['summary']}' starts in {max(1, round(mins))} minutes{where} "
                         f"(at {ev['start'].astimezone().strftime('%I:%M %p').lstrip('0')}).",
                "telegram": f"⏰ {ev['summary']} starts in {max(1, round(mins))} min{where}.",
            })
    return alerts


def _uid_num(uid) -> int:
    try:
        return int(uid)
    except (TypeError, ValueError):
        return 0


def _email_alerts(now_ts: float) -> list:
    """
    Important mail waiting to be announced. New mail is polled every EMAIL_POLL seconds;
    an alert stays queued across ticks until _tick() delivers it (so one held back by the
    cooldown, or by Alfred talking, isn't lost) or it is MAIL_ALERT_TTL old.
    """
    global _email_at
    if now_ts - _email_at >= EMAIL_POLL:
        _email_at = now_ts
        _poll_email(now_ts)
    for key, (_alert, queued_at) in list(_mail_pending.items()):
        if key in _announced or now_ts - queued_at > MAIL_ALERT_TTL:
            del _mail_pending[key]
    return [alert for alert, _ in _mail_pending.values()]


def _poll_email(now_ts: float):
    global _email_baseline, _email_high_uid
    try:
        from tools import email_tools
        if not email_tools.is_email_configured():
            return
        unread = email_tools.list_unread(max_count=10)
    except Exception as e:
        print(f"[Proactive] Email poll failed: {e}")
        return
    newest = max((_uid_num(m["uid"]) for m in unread), default=0)
    if _email_baseline is None:
        _email_baseline = {m["uid"] for m in unread}
        _email_high_uid = newest
        return
    # list_unread only returns the 10 newest unread mails, so reading one of them slides an
    # older unread mail into the window. IMAP UIDs only ever grow: mail at or below the
    # newest UID already seen is backlog, however it got into the window.
    fresh = [m for m in unread
             if m["uid"] not in _email_baseline and m["uid"] not in _email_seen
             and (_uid_num(m["uid"]) > _email_high_uid or not _uid_num(m["uid"]))]
    _email_high_uid = max(_email_high_uid, newest)
    _email_seen.update(m["uid"] for m in fresh)
    if not fresh:
        return
    for m, why in _important_emails(fresh):
        key = f"mail:{m['uid']}"
        sender = _sender_name(m["sender"])
        _mail_pending[key] = ({
            "key": key, "urgent": False, "kind": "email",
            "facts": f"New email from {sender}: '{m['subject']}'. {why}".strip(),
            "telegram": f"📩 {sender}: {m['subject']}\n{why}".strip(),
        }, now_ts)


def _sender_name(sender: str) -> str:
    """'"Dr. Rao" <rao@uni.edu>' -> 'Dr. Rao', so the address isn't read out letter by letter."""
    name = re.sub(r"<[^>]*>", "", sender or "").strip(" \"'")
    return name or (sender or "someone")


def _important_emails(mails: list) -> list:
    """Let the fast model decide which new mails deserve an interruption."""
    listing = "\n".join(f"{i}. From: {m['sender']} | Subject: {m['subject']} | {m['snippet'][:160]}"
                        for i, m in enumerate(mails))
    prompt = (
        f"Which of these new emails are worth interrupting {USER_NAME} for right now? "
        "Important: real people writing to them personally (professors, family, friends, employers), deadlines, "
        "interviews, security alerts, payments due. NOT important: newsletters, promotions, social notifications, "
        "automated digests, one-time codes.\n"
        f"{listing}\n\n"
        'Reply with JSON only: {"important": [{"index": <n>, "why": "<8 words max>"}]}'
    )
    try:
        import brain_pool
        res = brain_pool.quietly(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0, max_tokens=300, response_format={"type": "json_object"},
        )
        picks = json.loads(res.choices[0].message.content or "{}").get("important", [])
        out = []
        for p in picks:
            i = int(p.get("index", -1))
            if 0 <= i < len(mails):
                out.append((mails[i], str(p.get("why", "")).strip()))
        return out
    except Exception as e:
        print(f"[Proactive] Email triage failed: {e}")
        return []


def _sign_in_alerts(now: datetime) -> list:
    """Say it before the calendar goes quiet, not after."""
    try:
        from tools import calendar_tools
        if not os.path.exists(calendar_tools.TOKEN_PATH):
            return []
        gone, ends = calendar_tools._known_auth_error(), calendar_tools.sign_in_ends()
    except Exception as e:
        print(f"[Proactive] Calendar sign-in check failed: {e}")
        return []
    if not gone and not (ends and ends - now < timedelta(hours=30)):
        return []
    when = "has ended" if gone or ends <= now else f"ends {'today' if ends.date() == now.date() else 'tomorrow'}"
    return [{
        "key": f"signin:{now.date()}", "urgent": False, "kind": "sign-in", "telegram": "",
        "line": f"Your Google Calendar sign-in {when}, {{sir}}. Say \"sign in to my calendar\" and I'll open the page.",
        "facts": f"The Google Calendar sign-in {when}.",
    }]


# ── Asking how it went ─────────────────────────────────────────────────────

def _good_moment(now: datetime) -> bool:
    """To be asked about one's exam or one's date: alone, at the desk, and not in the middle of something."""
    if not _owner_present() or _busy() or _quiet_hours(now) or time.time() - _last_normal_at < NORMAL_COOLDOWN:
        return False
    if any(getattr(shared, flag, False) for flag in ("alfred_halted", "omega_active", "alfred_awake", "focus_mode_active")):
        return False
    if getattr(shared, "context_current_activity", "") in ("communication", "entertainment", "media"):
        return False
    try:
        import directed_speech_engine
        import greeting_engine
        facing, others = directed_speech_engine.presence()
        return not others and facing is not False and greeting_engine.gone_a_while()
    except Exception as e:
        print(f"[Proactive] {e}")
        return False


def _ask_after(now: datetime):
    global _last_normal_at
    import plans_engine
    import persona_engine
    if not plans_engine.enabled():
        return
    plans_engine.look(now)
    if not _good_moment(now):
        return
    question = plans_engine.question(persona_engine.get_active_persona().honorific, now)
    if question:
        print(f"[Proactive] asking: {question['line']}")
        plans_engine.speak_up(question)
        _last_normal_at = time.time()


# ── Delivery ───────────────────────────────────────────────────────────────

def _compose(alert: dict) -> str:
    import persona_engine
    persona = persona_engine.get_active_persona()
    title = persona.get_title(USER_NAME)
    try:
        import brain_pool
        res = brain_pool.quietly(
            messages=[
                {"role": "system", "content": (
                    f"{persona.personality_prompt}\n\nYou are interrupting {title} with something they should know. "
                    "Say ONE short spoken line (max 22 words), in character. It must carry the key facts: "
                    "who or what, and when (e.g. the sender and subject of an email, the event name and how soon). "
                    "Add nothing that isn't in the facts: no advice, no assumptions. "
                    "No greeting preamble, no quotes, no mood tags.")},
                {"role": "user", "content": alert["facts"]},
            ],
            temperature=0.6, max_tokens=200,
        )
        line = re.sub(r"\[MOOD:\s*\w+\]\s*", "", (res.choices[0].message.content or "").strip().strip('"'), flags=re.I)
        if line and _grounded(line, alert["facts"]):
            return line
        if line:
            print(f"[Proactive] Dropped a line with figures that aren't in the facts: {line!r}")
    except Exception as e:
        print(f"[Proactive] Composing failed, using a template: {e}")
    h = persona.honorific
    return f"Pardon the interruption, {h}. {alert['facts']}"


def _in_his_words(alert: dict) -> str:
    if "line" not in alert:
        return _compose(alert)
    import persona_engine
    return alert["line"].format(sir=persona_engine.get_active_persona().honorific)


def _numbers(text: str) -> set:
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+", text)}


def _grounded(line: str, facts: str) -> bool:
    """A rephrased alert may not contain a figure (minutes, a time, a date) the facts don't."""
    return _numbers(line) <= _numbers(facts)


def _deliver(alert: dict, now: datetime) -> bool:
    """True once the alert has been handled (spoken, sent, or deliberately dropped)."""
    global _last_normal_at, _spoke_at
    urgent = alert["urgent"]

    if not _owner_present():
        if urgent or alert["kind"] == "email":
            try:
                shared.push_notification(alert["telegram"])
            except Exception as e:
                print(f"[Proactive] Telegram send failed: {e}")
        return alert["kind"] != "sign-in"       # that one can wait until they are back

    if getattr(shared, "alfred_halted", False):
        return not urgent  # muted: keep an urgent one until unmuted (or until it expires)
    if not urgent:
        if _quiet_hours(now) or getattr(shared, "omega_active", False):
            return alert["kind"] != "sign-in"
        if time.time() - _last_normal_at < NORMAL_COOLDOWN:
            return False  # try again on a later tick
    if _busy():
        return False

    line = _in_his_words(alert)
    if _busy():  # a conversation started while we composed
        return False
    import persona_engine
    persona = persona_engine.get_active_persona()
    print(f"[Proactive] {alert['kind']}: {line}")
    shared.safe_speak(line, author=persona.display_name)
    _spoke_at = time.time()
    if not urgent:
        _last_normal_at = _spoke_at
    return True


def _tick():
    now_ts = time.time()
    now = datetime.now()
    alerts = _calendar_alerts(now_ts) + _email_alerts(now_ts) + _sign_in_alerts(now)
    # Urgent first; one spoken interruption per tick is plenty
    for alert in sorted(alerts, key=lambda a: not a["urgent"]):
        if alert["key"] in _announced:
            continue
        spoke_before = _spoke_at
        if _deliver(alert, now):
            _announced.add(alert["key"])
            _mail_pending.pop(alert["key"], None)
            if _spoke_at != spoke_before:
                return  # the rest stay queued for a later tick
    _ask_after(now)


def _loop():
    print("[Proactive] Engine started.")
    while _running:
        if _enabled():
            try:
                _tick()
            except Exception as e:
                print(f"[Proactive] Tick failed: {e}")
        for _ in range(TICK):
            if not _running:
                break
            time.sleep(1)
    print("[Proactive] Engine stopped.")


def start_proactive_daemon():
    global _running, _thread
    with _lock:
        if _running:
            return
        _running = True
        _thread = threading.Thread(target=_loop, daemon=True, name="ProactiveEngine")
        _thread.start()


def stop_proactive_daemon():
    global _running
    _running = False


def is_active() -> bool:
    return _running
