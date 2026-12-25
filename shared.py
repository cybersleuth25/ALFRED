import queue
import os
from dotenv import load_dotenv
try:
    import groq
except ImportError:
    groq = None


load_dotenv()

import threading


class EventBroadcaster:
    """Fan-out event bus: every subscriber (SSE client) gets its own copy of each event.

    Also behaves like a queue (put/get/get_nowait/empty) via a built-in default
    subscriber, so existing `event_queue.put(...)` callers keep working.
    """

    def __init__(self, maxsize: int = 1000):
        self._maxsize = maxsize
        self._subscribers = []
        self._lock = threading.Lock()
        self._default = queue.Queue(maxsize=maxsize)

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=self._maxsize)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def put(self, event):
        with self._lock:
            targets = [self._default] + list(self._subscribers)
        for q in targets:
            try:
                q.put_nowait(event)
            except queue.Full:
                # Slow/dead consumer: drop its oldest event rather than block producers
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass

    def get(self, block=True, timeout=None):
        return self._default.get(block, timeout)

    def get_nowait(self):
        return self._default.get_nowait()

    def empty(self):
        return self._default.empty()


# Global event bus for Server-Sent Events (SSE)
# Messages map to: {"type": "state", "value": "listening"} or {"type": "transcript", "value": "text", "author": "System"}
event_queue = EventBroadcaster()

# Global State Variables
focus_mode_active = False
current_state = "idle"
face_present = False
face_last_seen = 0.0                # when the camera last saw anyone at the desk (even a face too unclear to identify)
user_facing_camera = True
camera_checked_at = 0.0             # when the camera loop last looked for faces (0 = camera not running)
owner_seen_at = 0.0                 # when the camera last recognised the owner
last_assistant_speech_time = 0.0
last_speech_directed = True
force_wake = False
wake_command = ""               # what was said in the same breath as his name
awaiting_first_command = False  # called by name, and nothing asked yet: what comes next is for him
said_to_him = False             # the words being answered came with his name, or right after it
heard_otherwise = []            # other readings of those words, when the transcriber wasn't sure of them
alfred_awake = False
awaiting_study_confirmation = False
current_ai_mood = "calm"
speech_paused = False
gesture_detected = ""
alfred_halted = False
last_wake_phrase = ""

# Protocol Omega State (consumed by frontend via API/SSE)
omega_active = False
omega_lockdown = False
omega_session_id = None
omega_pomodoro_cycle = 0
omega_phase = "idle"            # "focus", "short_break", "long_break", "idle"
omega_phase_remaining = 0       # seconds remaining in current phase
omega_distractions = 0
omega_session_start = 0         # timestamp
omega_daily_goal_minutes = 240  # default: 4 hours
omega_daily_progress = 0        # minutes studied today
omega_streak = 0                # consecutive study days
unseen_incidents = []           # security incidents unviewed in UI

# --- LLM & Brain Configuration ---
REMOTE_LLM_MODEL = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
LOCAL_MODEL = os.getenv("LLM_FAST_MODEL", "llama-3.1-8b-instant")
USE_REMOTE_BRAIN = True # Force true since we are using Groq

# Reasoning models (gpt-oss) think before they answer, and the thinking counts
# against max_tokens: at the default effort a 120-token call came back with no
# content at all. Low effort answers in ~0.5s and keeps replies reliable.
REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "low")
_REASONING_MIN_TOKENS = 96


def _is_reasoning_model(model: str) -> bool:
    return "gpt-oss" in (model or "")


class _BrainCompletions:
    def __init__(self, inner):
        self._inner = inner

    def create(self, **kwargs):
        if _is_reasoning_model(kwargs.get("model", "")):
            kwargs.setdefault("reasoning_effort", REASONING_EFFORT)
            if kwargs.get("max_tokens") is not None:
                kwargs["max_tokens"] = max(kwargs["max_tokens"], _REASONING_MIN_TOKENS)
        return self._inner.chat.completions.create(**kwargs)


class _BrainClient:
    """Groq client wrapper that applies the reasoning-model settings to every chat call."""

    def __init__(self, inner):
        self._inner = inner
        self.chat = type("Chat", (), {})()
        self.chat.completions = _BrainCompletions(inner)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def without_retries(client):
    """The same client, failing at once on a rate limit instead of sleeping until it clears."""
    if isinstance(client, _BrainClient):
        return _BrainClient(client._inner.with_options(max_retries=0))
    return client


_http = None


def http_client():
    """One connection pool for the ears and the brain. The SDK's own forgets a connection after five idle seconds,
    less than the pause between two sentences, so transcribing and answering each dialled again: 0.35 s apiece.
    Not kept for minutes: after the laptop has slept, a dead connection looks like a slow one."""
    global _http
    if _http is None:
        import httpx
        _http = groq.DefaultHttpxClient(limits=httpx.Limits(max_connections=100, max_keepalive_connections=10, keepalive_expiry=90))
    return _http


def dial_ahead():
    """Open that connection while he is still saying "Sir?". Returns at once."""
    def dial():
        try:
            http_client().get("https://api.groq.com/openai/v1/models", timeout=5,
                              headers={"Authorization": f"Bearer {os.getenv('GROQ_API_KEY')}"})
        except Exception:
            pass
    if remote_client is not None:
        threading.Thread(target=dial, daemon=True, name="DialAhead").start()


# Clients
local_client = None
remote_client = None
try:
    if os.getenv("GROQ_API_KEY") and groq is not None:
        remote_client = _BrainClient(groq.Groq(api_key=os.getenv("GROQ_API_KEY"), http_client=http_client()))
        local_client = remote_client
except Exception as e:
    print(f"[System] Failed to initialize Groq client: {e}")

def push_meeting_state(state_dict: dict):
    """Pushes live Meeting Notetaker state to the HUD via SSE."""
    event_queue.put({"type": "meeting", "value": state_dict})

def get_brain(smart: bool = False):
    """Returns the active client and model name based on settings and need."""
    if smart and remote_client:
        return remote_client, REMOTE_LLM_MODEL
    return local_client, LOCAL_MODEL

def push_state(state_name: str):
    """Pushes a UI wave state change (idle, listening, processing, speaking)"""
    global current_state, last_assistant_speech_time
    import time
    if current_state == "speaking" and state_name in ["listening", "idle"]:
        last_assistant_speech_time = time.time()
    current_state = state_name
    event_queue.put({"type": "state", "value": state_name})

def push_mood(mood: str):
    """Pushes an AI emotional mood to the frontend Orb."""
    global current_ai_mood
    current_ai_mood = mood
    event_queue.put({"type": "mood", "value": mood})

def push_log(message: str, author: str = "System"):
    """Pushes a transcript log to the UI (author: System, User, Alfred)"""
    event_queue.put({"type": "transcript", "value": message, "author": author})

def push_caption(message: str):
    """Pushes a string to the UI to be rendered as 3D particle text."""
    event_queue.put({"type": "caption", "value": message})

def push_facts(show: bool = False):
    """What he knows about the user changed; show=True also opens the list in the console."""
    event_queue.put({"type": "facts", "value": "show" if show else "changed"})

def push_reminder(text: str):
    """A reminder has come due: the notch peeks with its text (and the desktop butler steps out)."""
    if text and str(text).strip():
        event_queue.put({"type": "reminder", "value": str(text).strip()})

def push_pause_state(paused: bool):
    """Pushes speech pause/resume state to the frontend."""
    global speech_paused
    speech_paused = paused
    event_queue.put({"type": "pause", "value": paused})

def push_gesture(gesture_name: str):
    """Pushes a detected gesture event to the frontend for visual feedback."""
    global gesture_detected
    gesture_detected = gesture_name
    event_queue.put({"type": "gesture", "value": gesture_name})

def push_globe(show: bool):
    """Shows or hides the globe intelligence view in the UI."""
    event_queue.put({"type": "globe", "value": show})

def push_mirror_mode(show: bool):
    """Toggles Smart Mirror UI mode."""
    event_queue.put({"type": "mirror", "value": show})

def push_omega_state():
    """Pushes the current Protocol Omega state to the frontend via SSE."""
    event_queue.put({"type": "omega", "value": {
        "active": omega_active,
        "lockdown": omega_lockdown,
        "phase": omega_phase,
        "remaining": omega_phase_remaining,
        "cycle": omega_pomodoro_cycle,
        "distractions": omega_distractions,
        "session_id": omega_session_id,
        "session_start": omega_session_start,
        "daily_goal": omega_daily_goal_minutes,
        "daily_progress": omega_daily_progress,
        "streak": omega_streak,
    }})

def push_lockdown_state(active: bool):
    """Pushes lockdown state update to frontend and updates omega state."""
    global omega_lockdown
    omega_lockdown = active
    event_queue.put({"type": "lockdown", "value": active})
    push_omega_state()

def push_persona_change(name: str, color: str, display_name: str, secondary_color: str = "", glow_color: str = "", theme_class: str = ""):
    """Pushes a persona change to the UI."""
    event_queue.put({"type": "persona", "value": {
        "name": name,
        "color": color,
        "display_name": display_name,
        "secondary_color": secondary_color,
        "glow_color": glow_color,
        "theme_class": theme_class
    }})

def push_swarm_progress(phase: str, active_agent: str, status_text: str, percent: int, sources_count: int = 0, topic: str = "", filename: str = ""):
    """Pushes real-time Research Swarm telemetry to the frontend via SSE."""
    event_queue.put({"type": "swarm_progress", "value": {
        "phase": phase,
        "active_agent": active_agent,
        "status_text": status_text,
        "percent": percent,
        "sources_count": sources_count,
        "topic": topic,
        "filename": filename
    }})

# ── Sentry & Vision Tracking State ──
sentry_active = False
threat_score = 0.0
threat_level = "none"
persons_detected = 0
hidden_mode = False
dominant_emotion = "calm"
face_x = 0.5
face_y = 0.5
tracked_subjects = []
tracked_subjects_list = []

def push_sentry_state():
    """Pushes real-time Sentry vision telemetry to the frontend via SSE."""
    event_queue.put({"type": "sentry", "value": {
        "active": sentry_active,
        "threat_level": threat_level,
        "threat_score": threat_score,
        "persons": persons_detected,
        "hidden": hidden_mode,
        "gesture": gesture_detected,
        "emotion": dominant_emotion,
        "face_x": face_x,
        "face_y": face_y,
        "unseen_incidents": unseen_incidents,
        "tracked_subjects": tracked_subjects_list
    }})

# ── Contextual Awareness State ──
context_current_activity = "idle"       # 'coding', 'studying', 'browsing', 'entertainment', etc.
context_activity_since = 0              # timestamp when current activity started
context_presence = "unknown"            # 'present', 'away', 'idle'
context_away_since = 0                  # timestamp when user left the desk
context_dwell_seconds = 0              # how long on same activity/content
context_last_intervention = 0          # timestamp of last proactive intervention

def push_context_state():
    """Pushes the current contextual awareness state to the frontend via SSE."""
    event_queue.put({"type": "context", "value": {
        "activity": context_current_activity,
        "activity_since": context_activity_since,
        "presence": context_presence,
        "away_since": context_away_since,
        "dwell_seconds": context_dwell_seconds,
    }})

def set_muted(muted: bool):
    """
    Muted: he says nothing, the camera is off, and nothing that is said is recorded or sent anywhere. All that is left is
    the laptop's own check for "Alfred, wake up" (stt_engine.called_while_muted). The button and "mute yourself" both do this.
    """
    global alfred_halted, alfred_awake
    if muted:
        alfred_halted = True
        alfred_awake = False
        try:
            import voice_engine
            voice_engine.stop_speaking()
        except Exception:
            pass
        push_pause_state(False)
        push_caption("")
    else:
        alfred_halted = False
    push_state("idle")
    try:
        event_queue.put_nowait({"type": "halted", "value": muted})
    except Exception:
        pass
    print(f"[System] {'Muted' if muted else 'No longer muted'}.")


def safe_speak(message: str, author: str = "Alfred") -> bool:
    """
    Centralized, thread-safe speech function used by background daemons
    (cron_engine, study_mentor, context_engine, etc.).
    Pushes state to UI, speaks via voice_engine, and restores previous state.
    """
    if not message or not message.strip():
        return False
    try:
        import voice_engine
        prev_state = current_state
        push_state("speaking")
        push_log(message, author)
        push_caption(message)
        voice_engine.speak(message)
        push_caption("")
        push_state("listening" if alfred_awake else "idle")
        return True
    except Exception as e:
        print(f"[shared.safe_speak] Error speaking: {e}")
        try:
            push_caption("")
            push_state("listening" if alfred_awake else "idle")
        except Exception:
            pass
        return False

def push_notification(message: str, author: str = None):
    """
    Sends a push notification to the user's phone via Telegram.
    This is a convenience wrapper — any module can call shared.push_notification()
    without needing to import telegram_notifier directly.
    Silently fails if Telegram is not configured.
    """
    try:
        import telegram_notifier
        if telegram_notifier.is_available():
            title, _, body = message.strip().partition("\n")
            if len(title) > 80:  # long one-liner: cut at a word boundary, the rest becomes the body
                cut = title.rfind(" ", 0, 80)
                cut = cut if cut > 20 else 80
                title, body = title[:cut], (title[cut:] + ("\n" + body if body else "")).strip()
            telegram_notifier.notify(title, body.strip(), category=author or "Alfred")
    except ImportError:
        pass
    except Exception:
        pass
