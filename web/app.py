import os
import sys

os.environ.setdefault("TQDM_DISABLE", "1")      # progress bars fill the log with thousands of lines

# ── Startup guard (runs before any heavy import) ──
# 1. Always run on the project venv, where the dependencies live.
# 2. Only one backend at a time: a second launch opens the running one instead.
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
_instance_mutex = None
if __name__ == '__main__':
    _venv_dir = os.path.join(_ROOT, 'venv')
    if os.path.isdir(_venv_dir) and os.path.normcase(os.path.abspath(sys.prefix)) != os.path.normcase(_venv_dir):
        _exe = 'pythonw.exe' if sys.executable.lower().endswith('pythonw.exe') else 'python.exe'
        import subprocess
        print(f"[System] Not running from the project venv ({sys.executable}); relaunching with venv\\Scripts\\{_exe}...")
        sys.exit(subprocess.call([os.path.join(_venv_dir, 'Scripts', _exe), os.path.abspath(__file__), *sys.argv[1:]]))

    if sys.platform == 'win32':
        import ctypes
        _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        _instance_mutex = _k32.CreateMutexW(None, False, "Local\\AlfredBackend")
        if ctypes.get_last_error() == 183 and os.getenv("ALFRED_APP_WINDOW") == "true":
            print("[System] Alfred is already running.")
            sys.exit(3)
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            print("[System] Alfred is already running; opening it instead of starting a second copy.")
            import webbrowser
            webbrowser.open("http://127.0.0.1:8000")
            sys.exit(0)

# ── Console capture ──
# Under pythonw (start_alfred.bat / .vbs) there is no console and every print() is
# lost, which hides what the voice loop heard. Keep it in logs/console.log instead.
if sys.stdout is None or os.getenv("ALFRED_CONSOLE_LOG", "").lower() == "true":
    class _TimestampedLog:
        LIMIT = 20 * 1024 * 1024      # per file, one old one kept: a line repeating in a loop must not fill the disk

        def __init__(self, path):
            self._path = path
            self._f = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
            self._size = os.path.getsize(path)
            self._at_line_start = True

        def _start_over(self):
            self._size = 0
            try:
                self._f.close()
                os.replace(self._path, self._path + ".1")
            except OSError:
                pass            # someone has it open: carry on in the same file
            self._f = open(self._path, "a", encoding="utf-8", errors="replace", buffering=1)

        def write(self, text):
            from datetime import datetime as _dt
            for piece in text.splitlines(keepends=True):
                if self._at_line_start and piece.strip():
                    self._f.write(_dt.now().strftime("[%H:%M:%S] "))
                self._f.write(piece.replace("\r", "\n"))
                self._at_line_start = piece.endswith(("\n", "\r"))
            self._size += len(text) + 12
            if self._size > self.LIMIT:
                self._start_over()
            return len(text)

        def flush(self):
            self._f.flush()

        def isatty(self):
            return False

        def reconfigure(self, **_kw):
            pass

    _log_dir = os.path.join(_ROOT, "logs")
    os.makedirs(_log_dir, exist_ok=True)
    _console_path = os.path.join(_log_dir, "console.log")
    try:
        if os.path.exists(_console_path) and os.path.getsize(_console_path) > 5 * 1024 * 1024:
            os.replace(_console_path, _console_path + ".1")  # keep one previous run's worth
    except OSError:
        pass
    sys.stdout = sys.stderr = _TimestampedLog(_console_path)
    print(f"\n===== Alfred starting (pid {os.getpid()}) =====")

import json
import re
import asyncio
import threading
import time
import random
import queue
import secrets
try:
    import webview
except ImportError:
    webview = None
import psutil
import requests
from datetime import datetime
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse
from dotenv import load_dotenv

load_dotenv()

USER_CITY = os.getenv("USER_CITY") or os.getenv("ALFRED_USER_LOCATION", "London").split(",")[0].strip()

# Make sure we can import from the parent directory
import sys
sys.path.append(os.path.join(os.path.dirname(__file__), '..'))

import shared
import alfred

# Import our new tracker components (optional — requires working grpc)
try:
    from tracker.analysis.panoptic import run_detection_cycle
    _tracker_available = True
except ImportError as e:
    print(f"[System] Tracker module unavailable (grpc issue on Python 3.14): {e}")
    _tracker_available = False
    async def run_detection_cycle():
        return {}

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup actions
    broadcast_task = asyncio.create_task(broadcast_loop())
    yield
    # Shutdown actions
    broadcast_task.cancel()

app = FastAPI(title="Alfred AI Protocol", lifespan=lifespan)

ALLOWED_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
]
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "testserver"}

# Per-launch secret. The HUD fetches it from /api/session-token (readable only by
# same-origin/allowed origins thanks to CORS) and sends it on every state-changing call.
SESSION_TOKEN = os.getenv("ALFRED_SESSION_TOKEN") or secrets.token_urlsafe(32)
TOKEN_HEADER = "X-Alfred-Token"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _host_allowed(host_header: str) -> bool:
    h = host_header or ""
    host = h[:h.find("]") + 1] if h.startswith("[") else h.split(":")[0]
    return host.lower() in ALLOWED_HOSTS


@app.middleware("http")
async def security_guard(request: Request, call_next):
    # Block DNS-rebinding: only answer to local host names
    if not _host_allowed(request.headers.get("host", "")):
        return JSONResponse({"error": "Invalid host"}, status_code=403)
    # Block drive-by CSRF: unsafe methods need the per-launch token
    if request.method not in _SAFE_METHODS:
        supplied = request.headers.get(TOKEN_HEADER, "")
        if not secrets.compare_digest(supplied, SESSION_TOKEN):
            return JSONResponse({"error": "Missing or invalid session token"}, status_code=403)
    return await call_next(request)


# Added after the guard so CORS wraps it (preflights and error responses get CORS headers)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/session-token")
async def api_session_token():
    return JSONResponse({"token": SESSION_TOKEN})


# ── Health checks ──
# Each probe returns {"ok", "detail", "fix"}. They read runtime state the engines
# already hold where possible; the mic probe enumerates devices (never opens a
# stream) and the camera probe never opens the webcam. Results are cached.

HEALTH_CACHE_TTL = 30.0
_health_cache = {"at": 0.0, "payload": None}
_health_lock = threading.Lock()
_PIP = r"venv\Scripts\python -m pip install"


def _installed(module_name: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


def _probe_memory():
    mem = sys.modules.get("memory_engine")
    if mem is not None and getattr(mem, "_st_model", None) is not None:
        return {"ok": True, "detail": f"Embedding model loaded ({getattr(mem, '_st_model_name', 'sentence-transformers')}).", "fix": None}
    if _installed("sentence_transformers"):
        return {"ok": True, "detail": "sentence-transformers installed; model loads on first memory search.", "fix": None}
    return {"ok": False, "detail": "sentence-transformers is not installed, so memory search is disabled.",
            "fix": f"{_PIP} sentence-transformers"}


def _probe_tts():
    ve = sys.modules.get("voice_engine")
    if ve is not None:
        if getattr(ve, "_kokoro_pipeline", None) is not None:
            return {"ok": True, "detail": "Kokoro (local neural voice).", "fix": None}
        if getattr(ve, "KOKORO_AVAILABLE", False):
            return {"ok": True, "detail": "Kokoro (initialises on first speech).", "fix": None}
        reason = getattr(ve, "KOKORO_INIT_ERROR", None)
        return {"ok": True, "detail": "Edge TTS (cloud)" + (f"; Kokoro unavailable: {reason}" if reason else "."), "fix": None}
    if _installed("kokoro") and _installed("soundfile"):
        return {"ok": True, "detail": "Kokoro installed; voice engine not loaded yet.", "fix": None}
    return {"ok": True, "detail": "Edge TTS (cloud); Kokoro not installed.", "fix": None}


def _probe_groq():
    if os.getenv("GROQ_API_KEY"):
        return {"ok": True, "detail": "GROQ_API_KEY is set.", "fix": None}
    return {"ok": False, "detail": "GROQ_API_KEY is missing, so the remote brain is offline.",
            "fix": "Add GROQ_API_KEY=... to the .env file and restart Alfred."}


def _probe_calendar():
    from tools import calendar_tools
    status = calendar_tools.get_calendar_auth_status()
    return {"ok": status["ok"], "detail": status["detail"],
            "fix": None if status["ok"] else f"{calendar_tools.why_not()}"}


def _probe_telegram():
    missing = [k for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_USER_ID") if not os.getenv(k)]
    if not missing:
        return {"ok": True, "detail": "Bot token and allowed user are set.", "fix": None}
    return {"ok": False, "detail": f"Missing {', '.join(missing)}.",
            "fix": f"Add {' and '.join(missing)} to the .env file and restart Alfred."}


def _probe_microphone():
    try:
        import pyaudio
    except ImportError:
        return {"ok": False, "detail": "PyAudio is not installed.", "fix": f"{_PIP} pyaudio"}
    pa = pyaudio.PyAudio()
    try:
        info = pa.get_default_input_device_info()
        return {"ok": True, "detail": f"Default input: {info.get('name', 'unknown')}.", "fix": None}
    except (IOError, OSError):
        return {"ok": False, "detail": "No default input device found.",
                "fix": "Plug in a microphone or enable one in Windows Sound settings."}
    finally:
        pa.terminate()


def _probe_camera():
    sec = sys.modules.get("security_engine")
    if sec is None or not sec.is_running():
        return {"ok": True, "detail": "Not in use (security engine is not running).", "fix": None}
    if getattr(shared, "alfred_halted", False):
        return {"ok": True, "detail": "Released while Alfred is halted.", "fix": None}
    if sec.get_latest_frame() is not None:
        return {"ok": True, "detail": "Webcam streaming.", "fix": None}
    return {"ok": False, "detail": "Security engine is running but receives no frames from the webcam.",
            "fix": "Check the webcam is connected and not in use by another app."}


HEALTH_CHECKS = [
    ("memory", "Memory embeddings", _probe_memory),
    ("tts", "Voice (TTS)", _probe_tts),
    ("groq", "Groq API key", _probe_groq),
    ("calendar", "Google Calendar", _probe_calendar),
    ("telegram", "Telegram", _probe_telegram),
    ("microphone", "Microphone", _probe_microphone),
    ("camera", "Camera", _probe_camera),
]


def _run_health_checks() -> dict:
    checks = []
    for check_id, label, probe in HEALTH_CHECKS:
        try:
            result = probe()
        except Exception as e:
            result = {"ok": False, "detail": f"Check failed: {e}", "fix": None}
        checks.append({"id": check_id, "label": label, "ok": bool(result["ok"]),
                       "detail": result["detail"], "fix": result.get("fix")})
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def get_health(force: bool = False) -> dict:
    with _health_lock:
        now = time.monotonic()
        if force or _health_cache["payload"] is None or now - _health_cache["at"] > HEALTH_CACHE_TTL:
            _health_cache["payload"] = _run_health_checks()
            _health_cache["at"] = now
        return _health_cache["payload"]


@app.get("/api/health")
async def api_health():
    return JSONResponse(await asyncio.to_thread(get_health))

@app.get("/api/coding")
async def api_coding(request: Request, job: int = 0):
    """What Claude Code is doing, for the Work page. It holds the user's source code, so unlike other reads it needs the token."""
    if not secrets.compare_digest(request.headers.get(TOKEN_HEADER, ""), SESSION_TOKEN):
        return JSONResponse({"error": "Missing or invalid session token"}, status_code=403)
    from tools import coding_jobs, show_project
    seen = await asyncio.to_thread(coding_jobs.view, job)
    return JSONResponse({**seen, "showing": show_project.now_showing()})


_CODING_BUTTONS = {
    "show": lambda n, project: ("show_project", {"project": project}),
    "stop": lambda n, project: ("coding_jobs", {"action": "stop", "job": n}),
    "open": lambda n, project: ("coding_jobs", {"action": "open", "job": n}),
    "keep": lambda n, project: ("finish_coding_job", {"keep": True, "job": n}),
    "discard": lambda n, project: ("finish_coding_job", {"keep": False, "job": n}),
    "close": lambda n, project: ("stop_showing", {}),
}


@app.get("/api/coding/now")
async def api_coding_now():
    """Which project Claude Code is on, for the notch: a name and a state, none of the code."""
    from tools import coding_jobs
    return JSONResponse({"job": await asyncio.to_thread(coding_jobs.brief), "now": time.time()})


@app.post("/api/coding")
async def api_coding_button(request: Request):
    """The buttons on the Work page. They go the same way as his spoken words, approval included."""
    from tools import coding_jobs, core_tools
    data = await request.json()
    job = coding_jobs._pick(int(data.get("job") or 0))
    button = _CODING_BUTTONS.get(data.get("action"))
    if button is None or job is None:
        return JSONResponse({"error": "Unknown action or job"}, status_code=400)
    said = str(await asyncio.to_thread(core_tools.execute_tool, *button(job["number"], job["name"])))
    asks = said.startswith("CONFIRMATION REQUIRED")
    return JSONResponse({"asks": asks, "ok": asks or not said.startswith("Error"), "said": re.sub(r"^(?:CONFIRMATION REQUIRED|Error): ", "", said)})


@app.get("/api/jobs")
async def api_jobs():
    """Last run / last error of every scheduled job (briefing, debrief, boot, ...)."""
    cron = sys.modules.get("cron_engine")  # only present when the scheduler runs in this process
    jobs = cron.get_job_status() if cron else {}
    # unauthenticated GET: expose only the exception type, never the message (may carry URLs/keys)
    for st in jobs.values():
        if st.get("error"):
            st["error"] = st["error"].split(":", 1)[0]
    return JSONResponse(jobs)


web_dir = os.path.dirname(__file__)
dist_dir = os.path.abspath(os.path.join(web_dir, '..', 'frontend', 'dist'))

if os.path.exists(dist_dir):
    app.mount("/assets", StaticFiles(directory=os.path.join(dist_dir, 'assets')), name="assets")

incident_dir = os.path.abspath(os.path.join(web_dir, '..', 'assets', 'incidents'))
os.makedirs(incident_dir, exist_ok=True)
app.mount("/incident_images", StaticFiles(directory=incident_dir), name="incident_images")

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    index_path = os.path.join(dist_dir, 'index.html')
    if os.path.exists(index_path):
        with open(index_path, 'r', encoding='utf-8') as f:
            return HTMLResponse(f.read())
    return HTMLResponse("<body><h1>Alfred</h1><p>UI Native Build Mode - Please run 'npm run build' in frontend folder</p></body>")

@app.get("/island", response_class=HTMLResponse)
async def island_route(request: Request):
    index_path = os.path.join(dist_dir, 'index.html')
    if os.path.exists(index_path):
        with open(index_path, 'r', encoding='utf-8') as f:
            return HTMLResponse(f.read())
    return HTMLResponse("<body><h1>Alfred Dynamic Island</h1></body>")

@app.get("/alfred_butler.jpg")
async def get_avatar_image():
    from fastapi.responses import FileResponse
    avatar_path = os.path.join(dist_dir, "alfred_butler.jpg")
    if os.path.exists(avatar_path):
        return FileResponse(avatar_path, media_type="image/jpeg")
    public_path = os.path.abspath(os.path.join(web_dir, '..', 'frontend', 'public', 'alfred_butler.jpg'))
    if os.path.exists(public_path):
        return FileResponse(public_path, media_type="image/jpeg")
    return Response(status_code=404)

ui_active_connections = 0

@app.get('/stream')
async def stream(request: Request):
    """EventSource endpoint for standard Alfred events."""
    global ui_active_connections
    ui_active_connections += 1
    subscriber = shared.event_queue.subscribe()

    async def delayed_shutdown():
        await asyncio.sleep(10.0)
        if ui_active_connections <= 0:
            print("\n[System] UI disconnected (Window closed). Shutting down Alfred backend...")
            os._exit(0)

    async def event_generator():
        global ui_active_connections
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    # Short timeout so the worker thread is released when the client leaves
                    event = await asyncio.to_thread(subscriber.get, True, 1.0)
                    yield json.dumps(event)
                except queue.Empty:
                    continue
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    print(f"Stream error: {e}")
                    await asyncio.sleep(1)
        finally:
            shared.event_queue.unsubscribe(subscriber)
            ui_active_connections -= 1
            # Closing the HUD quits Alfred (10s grace for reloads). The boot launchers set
            # ALFRED_EXIT_ON_UI_CLOSE=false so sentry/tripwire daemons keep running headless.
            if ui_active_connections <= 0 and os.getenv("ALFRED_EXIT_ON_UI_CLOSE", "true").lower() == "true":
                asyncio.create_task(delayed_shutdown())

    return EventSourceResponse(event_generator())

@app.post('/set_focus')
async def set_focus(request: Request):
    data = await request.json()
    shared.focus_mode_active = data.get('focus_mode', False)
    return {"status": "success", "focus_mode": shared.focus_mode_active}



# ==========================================
# FOCUS MODE (STUDY MENTOR) ENDPOINTS
# ==========================================

@app.get('/api/focus/status')
async def api_focus_status():
    """Returns the current real-time state of Focus Mode."""
    try:
        import shared
        return JSONResponse({
            "active": shared.omega_active,
            "lockdown": getattr(shared, 'omega_lockdown', False),
            "phase": shared.omega_phase,
            "remaining": shared.omega_phase_remaining,
            "cycle": shared.omega_pomodoro_cycle,
            "distractions": shared.omega_distractions,
            "session_id": shared.omega_session_id,
            "session_start": shared.omega_session_start,
            "daily_goal": getattr(shared, 'omega_daily_goal_minutes', 240),
            "daily_progress": getattr(shared, 'omega_daily_progress', 0),
            "streak": getattr(shared, 'omega_streak', 0),
        })
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/focus/history')
async def api_focus_history():
    """Returns the last 10 study sessions."""
    try:
        import memory_engine
        sessions = memory_engine.get_study_history(10)
        return JSONResponse({"sessions": sessions})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/focus/stats')
async def api_focus_stats():
    """Returns aggregate study stats."""
    try:
        import memory_engine
        stats = memory_engine.get_study_stats()
        return JSONResponse({"stats": stats})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/focus/toggle')
async def api_focus_toggle(request: Request):
    """Activates or deactivates Focus Mode from the frontend."""
    try:
        import study_mentor
        import shared
        
        data = await request.json()
        action = data.get('action', 'toggle')
        
        # Off the event loop: deactivate() writes an LLM report, and a blocked loop freezes /stream
        if action == 'activate':
            if not shared.omega_active:
                await asyncio.to_thread(study_mentor.activate)
                return JSONResponse({"status": "activated"})
        elif action == 'deactivate':
            if shared.omega_active:
                await asyncio.to_thread(study_mentor.deactivate)
                return JSONResponse({"status": "deactivated"})
        else: # toggle
            if shared.omega_active:
                await asyncio.to_thread(study_mentor.deactivate)
                return JSONResponse({"status": "deactivated"})
            else:
                await asyncio.to_thread(study_mentor.activate)
                return JSONResponse({"status": "activated"})
                
        return JSONResponse({"status": "unchanged"})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/focus/break')
async def api_focus_break():
    """Manually triggers a short break."""
    try:
        import study_mentor
        import shared
        if shared.omega_active and shared.omega_phase == "focus":
            with study_mentor._omega_lock:
                shared.omega_phase = "short_break"
                shared.omega_phase_remaining = 5 * 60
                shared.push_omega_state()
            return JSONResponse({"status": "break_started"})
        return JSONResponse({"status": "ignored"})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/focus/lockdown')
async def api_focus_lockdown():
    """Toggles Lockdown mode during an active study session."""
    try:
        import study_mentor
        import shared
        if not shared.omega_active:
            return JSONResponse({"error": "Focus Mode is not active"}, status_code=400)
        if getattr(shared, 'omega_lockdown', False):
            msg = study_mentor.disengage_lockdown()
            return JSONResponse({"status": "disengaged", "message": msg, "lockdown": False})
        else:
            msg = study_mentor.engage_lockdown()
            return JSONResponse({"status": "engaged", "message": msg, "lockdown": True})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# PERSONA ENGINE ENDPOINTS
# ==========================================

@app.get('/api/persona/active')
async def api_persona_active():
    """Returns the current active persona profile and color palette."""
    try:
        import persona_engine
        persona = persona_engine.get_active_persona()
        return JSONResponse(persona.to_dict())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/persona/list')
async def api_persona_list():
    """Returns all available personas."""
    try:
        import persona_engine
        personas = persona_engine.load_all_personas()
        return JSONResponse({name: p.to_dict() for name, p in personas.items()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/persona/switch')
async def api_persona_switch(request: Request):
    """Switches active persona by name."""
    try:
        import persona_engine
        data = await request.json()
        target = data.get("persona", "alfred")
        res = persona_engine.switch_persona(target)
        active = persona_engine.get_active_persona()
        return JSONResponse({"status": "success", "message": res, "active": active.to_dict()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# RESEARCH SWARM ENDPOINTS
# ==========================================

@app.get('/api/research/dossiers')
async def api_research_dossiers():
    """Lists all compiled research dossiers in Alfred_Workspace/research/."""
    try:
        research_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', 'Alfred_Workspace', 'research')
        )
        if not os.path.exists(research_dir):
            return JSONResponse({"dossiers": []})
        
        files = []
        for fname in os.listdir(research_dir):
            if fname.endswith('.md'):
                fpath = os.path.join(research_dir, fname)
                stat = os.stat(fpath)
                files.append({
                    "filename": fname,
                    "size_bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    "title": fname.replace(".md", "").replace("_", " ").title()
                })
        files.sort(key=lambda x: x["modified"], reverse=True)
        return JSONResponse({"dossiers": files})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/research/dossier/{filename}')
async def api_research_dossier_content(filename: str):
    """Fetches the markdown content of a specific dossier."""
    try:
        safe_name = os.path.basename(filename)
        research_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', 'Alfred_Workspace', 'research')
        )
        target_path = os.path.join(research_dir, safe_name)
        if not os.path.exists(target_path):
            return JSONResponse({"error": "Dossier not found"}, status_code=404)
        
        with open(target_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return JSONResponse({"filename": safe_name, "content": content})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/camera/feed')
async def camera_feed():
    """MJPEG stream of the security camera for the frontend."""
    import cv2
    import security_engine
    from starlette.responses import StreamingResponse
    
    async def generate_frames():
        while True:
            frame = security_engine.get_latest_frame()
            if frame is not None:
                # Resize for bandwidth efficiency
                small = cv2.resize(frame, (320, 240))
                _, buffer = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, 55])
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + buffer.tobytes() + b'\r\n')
            await asyncio.sleep(0.5)  # ~2 FPS
    
    return StreamingResponse(generate_frames(), media_type='multipart/x-mixed-replace; boundary=frame')

@app.get('/api/camera/status')
async def camera_status():
    """Returns whether the camera is available."""
    import security_engine
    frame = security_engine.get_latest_frame()
    return JSONResponse({"available": frame is not None})

@app.post('/api/incidents/clear')
async def clear_incidents():
    import shared
    shared.unseen_incidents = []
    shared.push_sentry_state()
    return JSONResponse({"status": "cleared"})

@app.get('/api/focus/heatmap')
async def api_focus_heatmap():
    """Returns hourly focus heatmap data for today."""
    try:
        import memory_engine
        data = memory_engine.get_hourly_focus_data()
        return JSONResponse({"heatmap": data})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================

# ==========================================
# CONTEXTUAL AWARENESS ENDPOINTS
# ==========================================

@app.get('/api/context/current')
async def api_context_current():
    """Returns the current contextual awareness state (activity, presence, dwell time)."""
    try:
        import context_engine
        return JSONResponse(context_engine.get_current_context())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/context/timeline')
async def api_context_timeline(minutes: int = 60):
    """Returns the activity timeline for the last N minutes."""
    try:
        import context_engine
        timeline = context_engine.get_activity_timeline(minutes)
        return JSONResponse({"timeline": timeline, "minutes": minutes})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# WORKFLOW ROUTINES ENDPOINTS
# ==========================================

@app.get('/api/routines')
async def api_get_routines():
    """Returns list of all configured routines."""
    try:
        import memory_engine
        return JSONResponse({"routines": memory_engine.get_all_routines()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/routines')
async def api_save_routine(req: Request):
    """Creates or updates a routine."""
    try:
        import memory_engine
        data = await req.json()
        name = data.get("name")
        display_name = data.get("display_name", name.title())
        triggers = data.get("trigger_phrases", [name])
        description = data.get("description", "")
        steps = data.get("steps", [])
        
        routine_id = memory_engine.save_routine(
            name=name,
            display_name=display_name,
            trigger_phrases=triggers,
            description=description,
            steps=steps,
            is_builtin=False
        )
        return JSONResponse({"success": True, "id": routine_id, "name": name})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/routines/execute')
async def api_execute_routine(req: Request):
    """Executes a routine by name or ID."""
    try:
        import routine_engine
        data = await req.json()
        name_or_id = data.get("name") or data.get("id")
        if not name_or_id:
            return JSONResponse({"error": "Routine name or id is required"}, status_code=400)
        res = routine_engine.execute_routine(name_or_id)
        return JSONResponse({"success": True, "message": res})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.delete('/api/routines/{routine_id}')
async def api_delete_routine(routine_id: int):
    """Deletes a custom routine."""
    try:
        import memory_engine
        deleted = memory_engine.delete_routine(routine_id)
        return JSONResponse({"success": deleted})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/facts')
async def api_facts():
    """Everything he has learned about the user, newest first."""
    import memory_engine
    return JSONResponse({"facts": memory_engine.get_user_facts()[::-1]})

@app.post('/api/facts')
async def api_add_fact(req: Request):
    """Puts a fact back after Undo, or adds one by hand."""
    import memory_engine
    data = await req.json()
    fact = " ".join(str(data.get("fact") or "").split())
    if not fact or len(fact) > 300:
        return JSONResponse({"error": "fact must be 1 to 300 characters"}, status_code=400)
    new_id = memory_engine.add_user_fact(fact, expires_on=data.get("expires_on") or None, quote=data.get("quote") or None)
    return JSONResponse({"success": True, "id": new_id})

@app.delete('/api/facts/{fact_id}')
async def api_delete_fact(fact_id: int):
    """Forgets one fact for good."""
    import memory_engine
    return JSONResponse({"success": memory_engine.delete_user_fact(fact_id)})

@app.post('/api/routines/generate')
async def api_generate_routine(req: Request):
    """Uses LLM to compile natural language into a structured routine."""
    try:
        import routine_engine
        data = await req.json()
        prompt = data.get("prompt", "")
        if not prompt:
            return JSONResponse({"error": "Prompt is required"}, status_code=400)
        res = routine_engine.create_routine_from_prompt(prompt)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# MOOD & EMOTIONAL INTELLIGENCE ENDPOINTS
# ==========================================

@app.get('/api/mood/current')
async def api_mood_current():
    """Returns current live emotion and recent dominant mood."""
    try:
        import mood_engine
        return JSONResponse(mood_engine.get_current_mood())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/mood/timeline')
async def api_mood_timeline(hours: int = 24):
    """Returns historical mood snapshots for charting."""
    try:
        import mood_engine
        timeline = mood_engine.get_mood_timeline(hours=hours)
        return JSONResponse({"timeline": timeline, "hours": hours})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# KNOWLEDGE GRAPH (SECOND BRAIN) ENDPOINTS
# ==========================================

@app.get('/api/knowledge/graph')
async def api_knowledge_graph():
    """Returns nodes and edges formatted for D3.js force graph visualization."""
    try:
        import knowledge_graph
        return JSONResponse(knowledge_graph.get_graph_data())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/knowledge/node/{name}')
async def api_knowledge_node(name: str, depth: int = 2):
    """Returns multi-hop subgraph around a specific entity."""
    try:
        import knowledge_graph
        subgraph = knowledge_graph.query_subgraph(name, depth=depth)
        return JSONResponse(subgraph)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/knowledge/extract')
async def api_knowledge_extract(req: Request):
    """Extracts entities and relationships from text and updates the graph."""
    try:
        import knowledge_graph
        data = await req.json()
        text = data.get("text", "")
        if not text:
            return JSONResponse({"error": "Text is required"}, status_code=400)
        res = knowledge_graph.extract_and_link_from_text(text)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/knowledge/query')
async def api_knowledge_query(req: Request):
    """Performs natural language query against the knowledge graph."""
    try:
        import knowledge_graph
        data = await req.json()
        query = data.get("query", "")
        summary = knowledge_graph.query_knowledge_summary(query)
        return JSONResponse({"summary": summary})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# FEATURE 5: SECURITY & DIGITAL TRIPWIRE ENDPOINTS
# ==========================================

@app.get('/api/security/incidents')
async def api_security_incidents(limit: int = 50, unresolved_only: bool = False):
    """Returns logged security incidents and evidence snapshot paths."""
    try:
        import memory_engine
        incidents = memory_engine.get_security_incidents(limit=limit, unresolved_only=unresolved_only)
        return JSONResponse({"incidents": incidents})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/security/incidents/resolve')
async def api_security_resolve(req: Request):
    """Marks a security incident as resolved."""
    try:
        import memory_engine
        data = await req.json()
        inc_id = data.get("id")
        if not inc_id:
            return JSONResponse({"error": "Incident id required"}, status_code=400)
        memory_engine.resolve_security_incident(int(inc_id))
        return JSONResponse({"success": True, "resolved_id": inc_id})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/security/kill_process')
async def api_security_kill_process(req: Request):
    """Kills a rogue or suspicious process by PID."""
    try:
        import tripwire_engine
        data = await req.json()
        pid = data.get("pid")
        if not pid:
            return JSONResponse({"error": "PID is required"}, status_code=400)
        res = tripwire_engine.kill_process(int(pid))
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/security/status')
async def api_security_status():
    """Returns live operational status of Digital Tripwire."""
    try:
        import tripwire_engine
        return JSONResponse(tripwire_engine.get_tripwire_status())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# SCREEN CO-PILOT ENDPOINTS
# ==========================================

@app.post('/api/screen/copilot')
async def api_screen_copilot(req: Request):
    """Executes Multimodal Screen Co-Pilot analysis."""
    try:
        import screen_copilot
        data = await req.json() if await req.body() else {}
        query = data.get("query", "What is on my screen?")
        mode = data.get("mode", "general")
        res = await asyncio.to_thread(screen_copilot.analyze_screen, query, mode=mode)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/screen/snapshot')
async def api_screen_snapshot():
    """Returns real-time JPEG capture of primary desktop."""
    try:
        import screen_copilot
        jpeg_bytes = screen_copilot.capture_screen_jpeg_bytes()
        return Response(content=jpeg_bytes, media_type="image/jpeg")
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# ACOUSTIC SENTRY EAR ENDPOINTS
# ==========================================

@app.post('/api/acoustic/toggle')
async def api_acoustic_toggle(req: Request):
    """Toggles acoustic ear monitoring."""
    try:
        import acoustic_engine
        data = await req.json() if await req.body() else {}
        enabled = data.get("enabled", True)
        if enabled:
            acoustic_engine.start_acoustic_daemon()
        else:
            acoustic_engine.stop_acoustic_daemon()
        return JSONResponse(acoustic_engine.get_status())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/acoustic/status')
async def api_acoustic_status():
    """Returns live status of acoustic sentry ear."""
    try:
        import acoustic_engine
        return JSONResponse(acoustic_engine.get_status())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# EVENING EXECUTIVE DEBRIEF ENDPOINTS
# ==========================================

@app.post('/api/debrief/run')
async def api_debrief_run(req: Request):
    """Generates and delivers the evening executive debrief."""
    try:
        import debrief_engine
        data = await req.json() if await req.body() else {}
        speak = data.get("speak", False)
        # Runs for as long as the debrief is being spoken: keep it off the event loop
        res = await asyncio.to_thread(debrief_engine.generate_executive_debrief, speak=speak)
        return JSONResponse(res)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/debrief/latest')
async def api_debrief_latest():
    """Fetches the latest markdown debrief report."""
    try:
        import debrief_engine
        return JSONResponse(debrief_engine.get_latest_debrief())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/command')
async def api_command(req: Request):
    """Executes a user command submitted via the UI command line."""
    try:
        import llm_engine, voice_engine, persona_engine, commands
        data = await req.json() if await req.body() else {}
        command_text = data.get("command", "").strip()
        if not command_text:
            return JSONResponse({"error": "Empty command"}, status_code=400)
            
        persona = persona_engine.get_active_persona()
        shared.push_log(command_text, author="User")
        
        # Check direct persona switch or fast paths
        target = persona_engine.extract_persona_name(command_text.lower())
        if target and any(phrase in command_text.lower() for phrase in commands.PERSONA_SWITCH):
            persona_engine.switch_persona(target)
            p = persona_engine.get_active_persona()
            reply = f"{p.display_name} online and ready."
            shared.push_log(reply, author=p.display_name)
            await asyncio.to_thread(voice_engine.speak, reply)
            return JSONResponse({"success": True, "reply": reply})

        shared.push_state("processing")
        # The model call and the speech both take seconds. On the event loop they froze the
        # /stream feed, so "Thinking" and the reply only reached the console after he finished talking.
        reply = await asyncio.to_thread(llm_engine.generate_response, command_text)
        if (reply or "").strip() == "[IGNORE]":
            # "not addressed to me" is a microphone verdict; something typed here always is
            reply = f"I didn't find a request in that, {persona.honorific}."
        
        shared.push_state("speaking")
        shared.push_log(reply, author=persona.display_name)
        shared.push_caption(reply)
        await asyncio.to_thread(voice_engine.speak, reply)
        shared.push_caption("")
        shared.push_state("idle")
        
        return JSONResponse({"success": True, "reply": reply})
    except Exception as e:
        shared.push_state("idle")
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# MEETING NOTETAKER & STUDIO ENDPOINTS
# ==========================================

@app.get('/api/meeting/status')
async def api_meeting_status():
    """Returns current live recording status of Meeting Notetaker."""
    try:
        from tools import developer_tools
        return JSONResponse(developer_tools.get_meeting_status_dict())
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/meeting/start')
async def api_meeting_start(req: Request):
    """Starts meeting recording from HUD."""
    try:
        data = await req.json() if await req.body() else {}
        title = data.get("title", "")
        from tools import developer_tools
        msg = developer_tools.meeting_notetaker("start", title=title)
        import shared
        shared.push_meeting_state(developer_tools.get_meeting_status_dict())
        return JSONResponse({"success": True, "message": msg, "status": developer_tools.get_meeting_status_dict()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/meeting/stop')
async def api_meeting_stop():
    """Stops meeting recording and returns generated executive notes."""
    try:
        from tools import developer_tools
        # Transcribes the whole recording and writes the minutes: off the event loop
        res = await asyncio.to_thread(developer_tools.meeting_notetaker, "stop")
        import shared
        shared.push_meeting_state(developer_tools.get_meeting_status_dict())
        return JSONResponse({"success": True, "notes": res, "status": developer_tools.get_meeting_status_dict()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/meeting/history')
async def api_meeting_history():
    """Returns list of past meeting markdown notes."""
    try:
        from tools import developer_tools
        notes = developer_tools.list_meeting_notes()
        return JSONResponse({"meetings": notes})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/meeting/note/{filename}')
async def api_meeting_get_note(filename: str):
    """Returns the markdown text of a specific meeting note."""
    try:
        from tools import developer_tools
        content = developer_tools.read_meeting_note(filename)
        if not content:
            return JSONResponse({"error": "Note not found"}, status_code=404)
        return JSONResponse({"filename": filename, "content": content})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# CHIEF OF STAFF & HUD INTELLIGENCE ENDPOINTS
# ==========================================

@app.get('/api/chief/agenda')
async def api_chief_agenda(date: str = "today"):
    """Returns agenda, conflicts, and focus slots for the HUD."""
    try:
        import chief_of_staff
        return JSONResponse({"agenda": chief_of_staff.get_quick_agenda(date)})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/chief/dossier')
async def api_chief_dossier():
    """Returns the master Chief of Staff executive dossier for the HUD."""
    try:
        import chief_of_staff
        return JSONResponse({"dossier": chief_of_staff.get_daily_executive_dossier()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/developer/git_status')
async def api_developer_git_status(project: str = ""):
    """Returns git status diff for a specific project or all projects for HUD."""
    try:
        from tools import developer_tools
        return JSONResponse({"status": developer_tools.git_status_diff(project)})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# SPEECH CONTROL ENDPOINTS (Pause / Resume / Status)
# ==========================================


@app.post('/api/speech/pause')
async def api_speech_pause():
    """Toggle pause/resume on Alfred's speech. Returns new state."""
    try:
        import voice_engine
        import shared
        new_paused = voice_engine.toggle_pause()
        shared.push_pause_state(new_paused)
        return JSONResponse({"paused": new_paused, "speaking": voice_engine.is_speaking()})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/speech/stop')
async def api_speech_stop():
    """Immediately halts Alfred's speech, clears caption, pauses the main loop, and stops the camera."""
    try:
        import shared
        shared.set_muted(True)
        return JSONResponse({"stopped": True, "halted": True})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.post('/api/speech/resume')
async def api_speech_resume():
    """Clears the halted flag so Alfred's main loop resumes listening, and restarts the camera."""
    try:
        import shared
        shared.set_muted(False)
        return JSONResponse({"halted": False})
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


def _shut_down_everything():
    """Everything that was started along with the server, then the server itself."""
    threading.Timer(5.0, lambda: os._exit(0)).start()       # whatever hangs below, he still goes off
    time.sleep(0.2)                                         # let the reply to this request out first
    print("[System] Shutting down: the app was closed.")

    def step(name, fn):
        try:
            fn()
        except Exception as e:
            print(f"[System] While shutting down ({name}): {e}")

    def voice():
        if "voice_engine" in sys.modules:
            sys.modules["voice_engine"].stop_speaking()

    def jobs():
        from tools import terminal_tools
        for job in terminal_tools.running_jobs():
            terminal_tools.background_jobs("stop", job.number)
        from tools import coding_jobs, show_project
        coding_jobs.stop_all()
        show_project.stop_showing()

    def camera():
        engine = sys.modules.get("security_engine")
        if engine:
            engine._running = False
            if engine._daemon_thread:
                engine._daemon_thread.join(timeout=2.5)

    for name, fn in (("voice", voice), ("terminal jobs", jobs), ("notch", _close_notch), ("camera", camera)):
        step(name, fn)
    sys.stdout.flush()
    os._exit(0)


@app.get('/api/shutdown')
async def api_shutdown_preview():
    """What closing him now would interrupt."""
    from tools import coding_jobs, terminal_tools
    return JSONResponse({"jobs": [j.purpose or j.command[:90] for j in terminal_tools.running_jobs()]
                         + [f"Claude Code in {j['name']}: {j['task'][:70]}" for j in coding_jobs.running()]})


@app.post('/api/shutdown')
async def api_shutdown():
    """Turns JARVIS off completely. The app window calls this when it is closed."""
    threading.Thread(target=_shut_down_everything, name="shutdown").start()
    return JSONResponse({"success": True})


_island_process = None
_NOTCH_CHOICE = os.path.join(os.path.expanduser("~"), ".alfred", "notch.json")     # desktop_island.py writes it too, when he is put away there


def _notch_on_desktop() -> bool:
    return _island_process is not None and _island_process.poll() is None


def _notch_wanted() -> bool:
    """He comes out onto the desktop with the app, unless the user put him away."""
    try:
        with open(_NOTCH_CHOICE, encoding="utf-8") as f:
            return json.load(f).get("on_desktop") is not False
    except (OSError, ValueError, AttributeError):
        return True


def _remember_notch(on_desktop: bool):
    try:
        os.makedirs(os.path.dirname(_NOTCH_CHOICE), exist_ok=True)
        with open(_NOTCH_CHOICE, "w", encoding="utf-8") as f:
            json.dump({"on_desktop": on_desktop}, f)
    except OSError as e:
        print(f"[Notch] Couldn't remember that: {e}")


def _close_notch():
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower().startswith("python"):
            try:
                if any(os.path.normcase(a) == os.path.normcase(os.path.join(_ROOT, "desktop_island.py")) for a in p.cmdline()) or (
                        "desktop_island.py" in p.cmdline() and os.path.normcase(p.cwd()) == os.path.normcase(_ROOT)):
                    p.kill()
            except psutil.Error:
                pass


def _open_notch() -> bool:
    """Start the desktop notch (desktop_island.py) if it isn't already running."""
    global _island_process
    import subprocess, sys
    if _notch_on_desktop():
        return False
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    venv_py = os.path.join(root, "venv", "Scripts", "pythonw.exe")
    python = venv_py if os.path.exists(venv_py) else sys.executable
    _island_process = subprocess.Popen([python, os.path.join(root, "desktop_island.py")], cwd=root)
    if os.getenv("ALFRED_APP_WINDOW") == "true":
        import jarvis_app
        jarvis_app.tie_to_this_process(_island_process)     # so it goes with him even if he crashes
    process = _island_process

    def watch():
        process.wait()
        shared.event_queue.put({"type": "island", "value": False})      # the one inside the app takes over again
    threading.Thread(target=watch, daemon=True).start()
    shared.event_queue.put({"type": "island", "value": True})
    return True


@app.get('/api/island')
async def api_island():
    return JSONResponse({"on_desktop": _notch_on_desktop()})


@app.post('/api/island/launch')
async def api_island_launch():
    launched = _open_notch()
    await asyncio.to_thread(_remember_notch, True)
    return JSONResponse({"status": "launched" if launched else "already_running"})


@app.post('/api/island/close')
async def api_island_close():
    await asyncio.to_thread(_remember_notch, False)
    await asyncio.to_thread(_close_notch)
    return JSONResponse({"status": "closed"})


@app.post('/api/calendar/sign-in')
async def api_calendar_sign_in():
    """Opens Google's sign-in page in the browser; the user does the rest there."""
    from tools import calendar_tools
    return JSONResponse({"said": await asyncio.to_thread(calendar_tools.sign_in)})


@app.get('/api/approval')
async def api_approval_status():
    """Pending risky tool call awaiting the user's Allow / Deny (shown in the notch)."""
    from tools import core_tools
    return JSONResponse({"pending": core_tools.pending_action_info(), "trusted": core_tools.always_allowed_count()})

@app.post('/api/approval/forget')
async def api_approval_forget():
    """Clears every command trusted with "Always"."""
    from tools import core_tools
    core_tools.forget_always_allowed()
    return JSONResponse({"success": True})

@app.post('/api/approval')
async def api_approval_decide(req: Request):
    """Allow or deny the pending risky tool call. Allowing it also finishes the job it was part of."""
    import laptop_commands, llm_engine, persona_engine
    data = await req.json()
    decision = data.get("decision")
    if decision not in ("confirm", "cancel", "always"):
        return JSONResponse({"error": "decision must be 'confirm', 'cancel' or 'always'"}, status_code=400)
    if decision != "cancel":
        shared.push_state("processing")
    try:
        result = await asyncio.to_thread(llm_engine.settle_approval, decision)
    finally:
        if decision != "cancel":
            shared.push_state("listening" if shared.alfred_awake else "idle")
    if result is None:
        return JSONResponse({"error": "Nothing pending"}, status_code=409)
    if decision == "cancel":
        shared.push_log(str(result), author="System")
    else:
        # The outcome used to go into the log and nowhere else. Spoken on its own thread: the card
        # shouldn't wait for him to finish talking.
        said = laptop_commands._spoken(result)
        said = said if len(said) <= 420 else said[:400].rsplit(" ", 1)[0] + "..."
        threading.Thread(target=shared.safe_speak, args=(said, persona_engine.get_active_persona().display_name), daemon=True).start()
    return JSONResponse({"success": True, "result": str(result)})

@app.get('/api/speech/status')
async def api_speech_status():
    """Returns whether Alfred is currently speaking, paused, and/or halted."""
    try:
        import voice_engine
        import shared
        return JSONResponse({
            "speaking": voice_engine.is_speaking(),
            "paused": voice_engine.is_paused(),
            "halted": getattr(shared, 'alfred_halted', False)
        })
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

# ==========================================
# COMMAND CENTER API ENDPOINTS (REAL DATA ONLY)
# ==========================================

@app.get('/api/system')
async def api_system():
    """Returns live system metrics via psutil."""
    try:
        cpu_percent = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage('/')
        net = psutil.net_io_counters()
        
        # Battery info
        battery = psutil.sensors_battery()
        battery_info = None
        if battery:
            battery_info = {
                "percent": battery.percent,
                "plugged": battery.power_plugged,
            }
        
        # Get top 5 processes by memory (uses 10s cache to avoid redundant psutil scans)
        procs = _get_cached_procs()
        
        return JSONResponse({
            "cpu": round(cpu_percent, 1),
            "ram_used": round(mem.used / (1024**3), 1),
            "ram_total": round(mem.total / (1024**3), 1),
            "ram_percent": mem.percent,
            "disk_used": round(disk.used / (1024**3), 1),
            "disk_total": round(disk.total / (1024**3), 1),
            "disk_percent": disk.percent,
            "net_sent": round(net.bytes_sent / (1024**2), 1),
            "net_recv": round(net.bytes_recv / (1024**2), 1),
            "battery": battery_info,
            "top_procs": procs
        })
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

@app.get('/api/osint')
async def api_osint():
    """Returns news headlines and earthquake data."""
    from tools.osint_tools import get_news, get_earthquakes
    try:
        news_raw = get_news("world")
        quake_raw = get_earthquakes()
        
        # Parse news into structured items
        news_items = []
        for line in news_raw.split('\n'):
            line = line.strip()
            if line.startswith('•'):
                news_items.append(line[1:].strip())
        
        # Parse earthquakes into structured items
        quake_items = []
        for line in quake_raw.split('\n'):
            line = line.strip()
            if line.startswith('•'):
                quake_items.append(line[1:].strip())
        
        return JSONResponse({
            "news": news_items[:6],
            "earthquakes": quake_items[:5],
            "updated": datetime.now().strftime("%H:%M:%S")
        })
    except Exception as e:
        return JSONResponse({"news": [], "earthquakes": [], "error": str(e)})

_civic_cache = {"time": 0, "data": None}

@app.get('/api/civic')
def api_civic():
    """Returns the AI District Health Score, cached for 12 hours."""
    from tools.osint_tools import generate_district_health_score
    import time
    from datetime import datetime
    
    current_time = time.time()
    # Cache for 12 hours (43200 seconds)
    if _civic_cache["data"] and (current_time - _civic_cache["time"]) < 43200:
        return JSONResponse(_civic_cache["data"])
        
    try:
        raw_score = generate_district_health_score()
        
        # Parse the concise summary format:
        # "The overall District Health Score for Chikkamagaluru is 66/100 (Grade: B). [Strength]. [Weakness]."
        score = 0
        grade = "N/A"
        
        import re
        score_match = re.search(r'is\s+(\d+)/100', raw_score)
        if score_match:
            score = int(score_match.group(1))
            
        grade_match = re.search(r'\(Grade:\s*([A-F][+-]?)\)', raw_score)
        if grade_match:
            grade = grade_match.group(1)
            
        # Clean up the summary by removing the first sentence
        summary = raw_score
        first_sentence_end = raw_score.find('). ')
        if first_sentence_end != -1:
            summary = raw_score[first_sentence_end + 3:].strip()
            
        data = {
            "score": score,
            "grade": grade,
            "summary": summary,
            "updated": datetime.now().strftime("%H:%M")
        }
        
        _civic_cache["time"] = current_time
        _civic_cache["data"] = data
        return JSONResponse(data)
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)

_weather_cache = None
_weather_cache_time = 0

@app.get('/api/weather')
async def api_weather():
    """Returns real weather data for the user's city from wttr.in with caching and fallback."""
    global _weather_cache, _weather_cache_time
    now = time.time()
    # Return cache if less than 5 minutes old
    if _weather_cache and (now - _weather_cache_time < 300):
        return JSONResponse(_weather_cache)

    try:
        url = f"https://wttr.in/{USER_CITY}?format=j1"
        resp = requests.get(url, timeout=6, headers={"User-Agent": "curl"})
        if resp.status_code == 200:
            data = resp.json()

            current = data.get("current_condition", [{}])[0]
            weather_today = data.get("weather", [{}])[0]
            astronomy = weather_today.get("astronomy", [{}])[0]
            hourly = weather_today.get("hourly", [])

            # Build 3-hour forecast
            current_hour = datetime.now().hour
            forecast = []
            for h in hourly:
                h_time = int(h.get("time", "0")) // 100
                if h_time >= current_hour and len(forecast) < 4:
                    forecast.append({
                        "time": f"{h_time:02d}:00",
                        "temp_c": h.get("tempC", "24"),
                        "rain_chance": int(h.get("chanceofrain", "0")),
                        "description": h.get("weatherDesc", [{}])[0].get("value", "Partly Cloudy")
                    })

            weather_res = {
                "city": USER_CITY,
                "temp_c": current.get("temp_C", "24"),
                "feels_like": current.get("FeelsLikeC", "25"),
                "humidity": current.get("humidity", "65"),
                "wind_kmph": current.get("windspeedKmph", "12"),
                "description": current.get("weatherDesc", [{}])[0].get("value", "Partly Cloudy"),
                "rain_chance": forecast[0]["rain_chance"] if forecast else 0,
                "sunrise": astronomy.get("sunrise", "06:12 AM"),
                "sunset": astronomy.get("sunset", "06:38 PM"),
                "forecast": forecast,
                "updated": datetime.now().strftime("%H:%M:%S")
            }
            _weather_cache = weather_res
            _weather_cache_time = now
            return JSONResponse(weather_res)
    except Exception as e:
        print(f"[Weather API] wttr.in query failed: {e}")

    # Return cached data if available even if older
    if _weather_cache:
        return JSONResponse(_weather_cache)

    # Return safe fallback so WeatherPanel never stays stuck on 'Acquiring data...'
    return JSONResponse({
        "city": USER_CITY,
        "temp_c": "24",
        "feels_like": "25",
        "humidity": "62",
        "wind_kmph": "11",
        "description": "Partly Cloudy",
        "rain_chance": 10,
        "sunrise": "06:15 AM",
        "sunset": "06:40 PM",
        "forecast": [
            {"time": "12:00", "temp_c": "26", "rain_chance": 10, "description": "Partly Cloudy"},
            {"time": "15:00", "temp_c": "27", "rain_chance": 20, "description": "Sunny"},
            {"time": "18:00", "temp_c": "23", "rain_chance": 15, "description": "Clear"},
            {"time": "21:00", "temp_c": "20", "rain_chance": 5, "description": "Clear"}
        ],
        "updated": datetime.now().strftime("%H:%M:%S")
    })

@app.get('/api/tracker')
async def api_tracker():
    """Returns ISS position and crypto prices."""
    
    def _fetch_iss():
        try:
            r = requests.get("http://api.open-notify.org/iss-now.json", timeout=5)
            if r.status_code == 200:
                pos = r.json().get("iss_position", {})
                return {"lat": float(pos.get("latitude", 0)), "lng": float(pos.get("longitude", 0))}
        except Exception:
            pass
        return {"lat": 0, "lng": 0}
    
    def _fetch_crypto():
        try:
            r = requests.get("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true", timeout=5)
            if r.status_code == 200:
                data = r.json()
                return {
                    "BTC": {"price": data.get("bitcoin", {}).get("usd", 0), "change": round(data.get("bitcoin", {}).get("usd_24h_change", 0), 2)},
                    "ETH": {"price": data.get("ethereum", {}).get("usd", 0), "change": round(data.get("ethereum", {}).get("usd_24h_change", 0), 2)},
                    "SOL": {"price": data.get("solana", {}).get("usd", 0), "change": round(data.get("solana", {}).get("usd_24h_change", 0), 2)}
                }
        except Exception:
            pass
        return {}
    
    # Run both fetches concurrently without blocking the event loop
    iss, crypto = await asyncio.gather(
        asyncio.to_thread(_fetch_iss),
        asyncio.to_thread(_fetch_crypto)
    )
    
    return JSONResponse({"iss": iss, "crypto": crypto, "updated": datetime.now().strftime("%H:%M:%S")})

# ── Cached process list (reduces psutil overhead from 3s polls) ──
_proc_cache = {"data": [], "ts": 0}

def _get_cached_procs():
    now = time.time()
    if now - _proc_cache["ts"] > 10:  # Cache for 10 seconds
        procs = []
        for p in psutil.process_iter(['name', 'memory_percent', 'cpu_percent']):
            try:
                info = p.info
                if info['memory_percent'] and info['memory_percent'] > 0.1:
                    procs.append({"name": info['name'][:20], "mem": round(info['memory_percent'], 1), "cpu": round(info['cpu_percent'] or 0, 1)})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        procs.sort(key=lambda x: x['mem'], reverse=True)
        _proc_cache["data"] = procs[:5]
        _proc_cache["ts"] = now
    return _proc_cache["data"]

_NOW_PLAYING_RE = re.compile(
    r"^(?:(?P<status>Playing|Paused|Currently playing|Now playing):\s*)?(?P<song>.+?) by (?P<artist>.+?)"
    r"(?: \(from (?P<album>.*?)\))?(?: \[(?P<pm>\d+):(?P<ps>\d{2})/(?P<dm>\d+):(?P<ds>\d{2})\])?\s*$"
)


def _parse_now_playing(result: str) -> dict:
    """Turns core_tools.get_now_playing()'s sentence into the HUD's now-playing dict."""
    lowered = result.lower()
    if "not playing" in lowered or "error" in lowered or "no active" in lowered or "failed" in lowered or " by " not in result:
        return {"playing": False}
    m = _NOW_PLAYING_RE.match(result.strip())
    if not m:
        return {"playing": False}
    out = {
        "song": m["song"].strip().strip('"').strip("'"),
        "artist": m["artist"].strip() or "Unknown",
        "playing": m["status"] != "Paused",
    }
    if m["album"]:
        out["album"] = m["album"]
    if m["pm"] is not None:
        # get_now_playing reports whole seconds, so these are second-accurate
        out["progress_ms"] = (int(m["pm"]) * 60 + int(m["ps"])) * 1000
        out["duration_ms"] = (int(m["dm"]) * 60 + int(m["ds"])) * 1000
    return out


_playing_seen = (0.0, None)
_playing_lock = asyncio.Lock()


@app.get('/api/spotify/now_playing')
async def api_spotify_now_playing():
    """Returns what is currently playing on Spotify (with progress_ms/duration_ms when known)."""
    global _playing_seen
    # The app and the desktop notch both ask every few seconds: Spotify hears about it once
    async with _playing_lock:
        at, seen = _playing_seen
        age = time.monotonic() - at
        if seen is None or age > 4:
            try:
                from tools.core_tools import get_now_playing
                seen = _parse_now_playing(await asyncio.to_thread(get_now_playing))
            except Exception as e:
                return JSONResponse({"playing": False, "error": str(e)})
            _playing_seen, age = (time.monotonic(), seen), 0
    if seen.get("playing") and "progress_ms" in seen:
        seen = {**seen, "progress_ms": min(seen["duration_ms"], seen["progress_ms"] + int(age * 1000))}
    return JSONResponse(seen)


@app.post('/api/spotify/control')
async def api_spotify_control(request: Request):
    """The music buttons on the notch."""
    global _playing_seen
    from tools import core_tools
    act = {"pause": core_tools.spotify_pause, "resume": core_tools.spotify_resume,
           "next": core_tools.spotify_skip, "previous": core_tools.spotify_previous}.get((await request.json()).get("action"))
    if act is None:
        return JSONResponse({"error": "Unknown action"}, status_code=400)
    said = str(await asyncio.to_thread(act))
    _playing_seen = (0.0, None)
    ok = not said.startswith(("Could not", "Failed", "Spotify playback access"))
    return JSONResponse({"ok": ok, "said": said})

# ==========================================
# Geospatial Tracker WebSockets
# ==========================================
connected_clients: list[WebSocket] = []

@app.websocket("/ws/live")
async def websocket_endpoint(ws: WebSocket):
    origin = ws.headers.get("origin")
    if (origin and origin not in ALLOWED_ORIGINS) or not _host_allowed(ws.headers.get("host", "")):
        await ws.close(code=1008)
        return
    await ws.accept()
    connected_clients.append(ws)
    try:
        while True:
            await ws.receive_text()  # keep-alive
    except WebSocketDisconnect:
        connected_clients.remove(ws)
    except Exception as e:
        if ws in connected_clients:
            connected_clients.remove(ws)

async def broadcast_loop():
    """Runs every 10 seconds — pulls data from Gemini / OpenSky and broadcasts."""
    print("[System] Background Geospatial broadcast loop started.")
    while True:
        try:
            if connected_clients:
                geojson = await run_detection_cycle()
                payload = json.dumps(geojson)
                for client in connected_clients.copy():
                    try:
                        await client.send_text(payload)
                    except:
                        if client in connected_clients:
                            connected_clients.remove(client)
        except Exception as e:
            print(f"Cycle error: {e}")
        await asyncio.sleep(10)  # Polling interval

# The broadcast_loop is now started by the FastAPI lifespan manager above.

def _kill_stale_port(port):
    """Kill any leftover process holding our port (prevents [Errno 10048] on restart)."""
    try:
        for conn in psutil.net_connections(kind='inet'):
            if conn.laddr.port == port and conn.status == 'LISTEN':
                try:
                    proc = psutil.Process(conn.pid)
                    # Don't kill ourselves
                    if proc.pid == os.getpid():
                        continue
                    # Only kill a leftover Alfred backend, never an unrelated app on the port
                    cmdline = " ".join(proc.cmdline()).lower()
                    if "python" not in proc.name().lower() or "app.py" not in cmdline:
                        print(f"[System] Port {port} is held by {proc.name()} (PID {proc.pid}); not killing it.")
                        continue
                    print(f"[System] Killing stale process on port {port}: {proc.name()} (PID {proc.pid})")
                    proc.kill()
                    proc.wait(timeout=5)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
                    pass
    except Exception as e:
        print(f"[System] Port cleanup warning: {e}")

def run_uvicorn():
    import uvicorn
    _kill_stale_port(8000)
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == '__main__':
    # Start Alfred's logic loop in a background daemon thread
    alfred_thread = threading.Thread(target=alfred.main_loop, daemon=True)
    alfred_thread.start()
    
    # Start the FastAPI server in a background thread
    server_thread = threading.Thread(target=run_uvicorn, daemon=True)
    server_thread.start()
    
    # Telegram bot is started by alfred.main_loop()

    # Start the Screen-Pipe Infinite Memory Daemon
    try:
        import screen_pipe
        screen_pipe.start_daemon()
    except Exception as e:
        print(f"[System] Failed to start Screen Pipe Daemon: {e}")
    
    # Launch Alfred as a standalone desktop app using Chrome/Edge --app mode
    # This creates a clean, frameless window (no tabs, no address bar) like Spotify
    import subprocess, shutil
    
    url = 'http://127.0.0.1:8000'
    browser_process = None

    # Wait up to 6 seconds for Uvicorn to be ready
    print("[System] Waiting for backend server to initialize...")
    for _ in range(12):
        try:
            r = requests.get(url, timeout=0.5)
            if r.status_code == 200:
                break
        except Exception:
            time.sleep(0.5)
    
    if os.getenv("ALFRED_APP_WINDOW") == "true":
        # jarvis_app.py has a window of its own and stops this process when it is closed
        if _notch_wanted():
            _open_notch()
        while True:
            time.sleep(3600)

    # Try Microsoft Edge first (pre-installed on Windows), then Chrome
    browser_paths = [
        shutil.which('msedge') or r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        shutil.which('chrome') or r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        shutil.which('chromium'),
    ]
    
    for browser in browser_paths:
        if browser and os.path.exists(browser):
            print(f"\n[System] Launching Alfred Protocol as Desktop App via {os.path.basename(browser)}...")
            browser_process = subprocess.Popen([browser, f'--app={url}', '--window-size=1400,850'])
            break
    
    if not browser_process:
        import webbrowser
        print(f"\n[System] Opening Alfred Protocol in default browser...")
        webbrowser.open(url)
    
    # Keep the main thread alive
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[System] Alfred shutting down. Goodbye, sir.")
        os._exit(0)
