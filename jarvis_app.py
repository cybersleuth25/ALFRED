"""
JARVIS as an app: one window, and nothing left running once it is closed.

Opening it starts the server (web/app.py); closing it stops the server and everything that came with
it: microphone, camera, notch, Telegram bot, background terminal jobs. The server is also tied to this
process by a Windows job object, so it can't be left behind even if the window crashes or is ended from
Task Manager. Programs he opened for the user (Chrome, VS Code) are not tied to it and stay open.

JARVIS.exe (launcher/JarvisLauncher.cs) starts this file. Log: logs/app.log, server log: logs/console.log.
"""

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

ROOT = os.path.dirname(os.path.abspath(__file__))
TITLE = "JARVIS"
APP_ID = "JARVIS.Assistant"                  # the same in the shortcuts, or the taskbar shows two icons
ICON = os.path.join(ROOT, "assets", "jarvis.ico")
# The tests run a small stand-in server on another port, beside a JARVIS that may be in use
PORT = int(os.getenv("JARVIS_APP_PORT", "8000"))
BACKEND = json.loads(os.getenv("JARVIS_APP_BACKEND", "null")) or [
    os.path.join(ROOT, "venv", "Scripts", "python.exe"), os.path.join(ROOT, "web", "app.py")]
_TEST = "" if PORT == 8000 else str(PORT)
MARK = f"JarvisAppWindow{_TEST}"
STATE_FILE = os.path.join(ROOT, "Alfred_Workspace", f"app_window{_TEST}.json")
STORAGE = os.path.join(ROOT, "Alfred_Workspace", f"app_storage{_TEST}")
URL = f"http://127.0.0.1:{PORT}"
SLOW_START_SECONDS = 120
STOP_SECONDS = 7
ALREADY_RUNNING = 3                            # web/app.py's exit code when another copy got there first

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
_user32.GetPropW.restype = wintypes.HANDLE
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]


# ── The server, tied to this process ───────────────────────────────────────

class _BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _EXTENDED(ctypes.Structure):
    _fields_ = [("Basic", _BASIC), ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _make_job():
    """Windows ends everything in this job when our handle to it goes, however we end. The venv's python.exe
    is a stub that runs the real one in a job of its own with the same rule, so that goes too."""
    job = _kernel32.CreateJobObjectW(None, None)
    info = _EXTENDED()
    # KILL_ON_JOB_CLOSE | SILENT_BREAKAWAY_OK: what the server itself starts (the user's apps) isn't included
    info.Basic.LimitFlags = 0x2000 | 0x1000
    if not job or not _kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        print(f"[App] No job object ({ctypes.get_last_error()}); relying on a normal shutdown")
        return None
    return job


_ties = []


def tie_to_this_process(process) -> bool:
    """End `process` when this one ends, whatever ends it."""
    job = _make_job()
    if job:
        _ties.append(job)
    return bool(job and _kernel32.AssignProcessToJobObject(job, int(process._handle)))


def _request(path: str, method: str = "GET", timeout: float = 1.0, token: str = ""):
    """(status, parsed json or None); status 0 if nothing answered."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(URL + path, method=method, data=b"" if method == "POST" else None,
                                     headers={"X-Alfred-Token": token} if token else {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError):
        return 0, None


def _token() -> str:
    return ((_request("/api/session-token")[1]) or {}).get("token", "")


class Server:
    def __init__(self):
        self.process = None
        self.job = _make_job()

    def is_up(self) -> bool:
        return bool(_token())

    def start(self):
        """Start it, unless one is running already (then closing the window stops that one)."""
        if self.is_up():
            print("[App] A server is already running; using it")
            self.process = None
            return
        env = {**os.environ, "ALFRED_APP_WINDOW": "true", "ALFRED_EXIT_ON_UI_CLOSE": "false", "ALFRED_CONSOLE_LOG": "true"}
        # A console nobody sees, rather than none: command-line tools he runs would each flash one up
        self.process = subprocess.Popen(BACKEND, cwd=ROOT, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        if self.job and not _kernel32.AssignProcessToJobObject(self.job, int(self.process._handle)):
            print(f"[App] Could not tie the server to the window ({ctypes.get_last_error()})")
        print(f"[App] Server starting (pid {self.process.pid})")

    def has_ended(self) -> bool:
        return self.process is not None and self.process.poll() is not None

    def unfinished_work(self) -> list:
        return ((_request("/api/shutdown", timeout=0.6)[1]) or {}).get("jobs", [])

    def stop(self):
        """Ask it to shut down properly; end it if it hasn't within a few seconds."""
        t0 = time.time()
        if self.has_ended():
            return
        status, _ = _request("/api/shutdown", "POST", 2.0, _token())
        while time.time() - t0 < STOP_SECONDS and status == 200:
            if self.has_ended() or (self.process is None and _request("/api/session-token", timeout=0.3)[0] == 0):
                break
            time.sleep(0.1)
        if self.process is not None:
            if not self.has_ended():
                print("[App] The server didn't stop by itself; ending it")
                if self.job:
                    _kernel32.TerminateJobObject(self.job, 0)
                self.process.kill()
                self.process.wait(5)
        elif _request("/api/session-token", timeout=0.3)[0]:
            _end_other_server()
        print(f"[App] Server off after {time.time() - t0:.1f}s")


def _end_other_server():
    """A server this window didn't start and that won't stop when asked (an older version). Only ever
    this folder's web/app.py."""
    import psutil
    for c in psutil.net_connections("tcp"):
        if c.laddr and c.laddr.port == PORT and c.status == psutil.CONN_LISTEN and c.pid:
            try:
                p = psutil.Process(c.pid)
                command = " ".join(p.cmdline()).replace("/", "\\").lower()
                if command.endswith("web\\app.py") and os.path.normcase(p.cwd()) == os.path.normcase(ROOT):
                    p.kill()
            except psutil.Error as e:
                print(f"[App] Could not end the other server: {e}")


# ── The window ─────────────────────────────────────────────────────────────

_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>JARVIS</title><style>
:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;height:100vh;display:grid;place-content:center;justify-items:center;gap:28px;background:#0f0f0e;
color:#eceae3;font:15px/1.5 "Segoe UI Variable Text","Segoe UI",sans-serif;text-align:center;user-select:none;cursor:default}
i{width:92px;height:92px;border-radius:50%;background:radial-gradient(circle at 38% 34%,#f3dcae,#cfa85e 42%,#5d4720 78%,#2a2110);animation:b 2.8s ease-in-out infinite}
.off i{animation:none;filter:grayscale(1) brightness(.45)}h1{margin:0 0 4px;font-size:20px;font-weight:500}p{margin:0;color:#a5a297;max-width:44ch}
button{margin-top:18px;padding:9px 20px;border:0;border-radius:99px;background:#cfa85e;color:#17130a;font:500 14px "Segoe UI",sans-serif;cursor:pointer}
button:focus-visible{outline:2px solid #eceae3;outline-offset:3px}@keyframes b{50%{transform:scale(1.07);filter:brightness(1.18)}}
@media (prefers-reduced-motion:reduce){i{animation:none}}</style><body class="[[kind]]"><i></i><div><h1>[[head]]</h1><p id="t">[[text]]</p>[[extra]]</div></body></html>"""


def _page(**parts) -> str:
    page = _PAGE
    for name, value in parts.items():
        page = page.replace(f"[[{name}]]", value)
    return page


def _starting_page() -> str:
    return _page(kind="", head="JARVIS is waking up", text="Starting his voice, eyes and memory.",
                 extra="<script>setTimeout(()=>{t.textContent='Still loading. The first start after switching on the laptop takes longest.'},15000)</script>")


def _stopped_page(text: str) -> str:
    return _page(kind="off", head="JARVIS stopped", text=text,
                 extra="<button onclick=\"this.disabled=true;pywebview.api.start_again()\">Start again</button>")


class App:
    def __init__(self, minimised=False):
        self.minimised = minimised              # how he starts with Windows: ready in the taskbar, not in the way
        self.was_in_front = _user32.GetForegroundWindow()
        self.server = Server()
        self.window = None
        self.hwnd = None
        self.closing = False

    # called from the "Start again" button
    def start_again(self):
        self.window.load_html(_starting_page())
        threading.Thread(target=self._bring_up, daemon=True).start()

    def _bring_up(self):
        try:
            self.server.start()
        except OSError as e:
            print(f"[App] Could not start the server: {e}")
            self.window.load_html(_stopped_page("His server couldn't be started. The reason is in logs\\app.log."))
            return
        t0 = time.time()
        while not self.closing:
            if self.server.is_up():
                print(f"[App] Ready after {time.time() - t0:.1f}s")
                self.window.load_url(URL)
                return self._watch()
            if self.server.has_ended() and self.server.process.returncode == ALREADY_RUNNING:
                print("[App] Another copy is already starting; waiting for that one")
                self.server.process = None
            if self.server.has_ended() or time.time() - t0 > SLOW_START_SECONDS:
                self.window.load_html(_stopped_page("He couldn't start. The reason is at the end of logs\\console.log."))
                return
            time.sleep(0.25)

    def _watch(self):
        """If the server dies while the window is open, say so instead of showing a frozen page."""
        missed = 0
        while not self.closing:
            time.sleep(1.5)
            if self.server.process is None:
                missed = 0 if _request("/api/session-token", timeout=3)[0] else missed + 1
            if (self.server.has_ended() or missed >= 3) and not self.closing:
                print("[App] The server stopped on its own")
                self.window.load_html(_stopped_page("Something went wrong and his server closed. Nothing is running now."))
                return

    # ── window events ──

    def _on_shown(self):
        self.hwnd = int(self.window.native.Handle.ToInt64())
        _user32.SetPropW(self.hwnd, MARK, 1)
        dwm = ctypes.windll.dwmapi
        for attribute, value in ((20, 1), (35, 0x0E0F0F), (36, 0xE3EAEC)):      # dark title bar in the page's colours
            dwm.DwmSetWindowAttribute(wintypes.HWND(self.hwnd), attribute, ctypes.byref(ctypes.c_int(value)), 4)
        _restore_place(self.hwnd, self.minimised)
        if self.minimised and self.was_in_front:
            _user32.SetForegroundWindow(self.was_in_front)      # whatever was being typed carries on there
        threading.Thread(target=self._bring_up, daemon=True).start()

    def _on_closing(self):
        """Returning False keeps the window open."""
        jobs = self.server.unfinished_work()
        if jobs:
            text = f"JARVIS is still working on this:\n\n{chr(10).join(jobs[:4])}\n\nClosing him stops it. Close anyway?"
            if _user32.MessageBoxW(self.hwnd, text, TITLE, 0x1 | 0x30 | 0x100) != 1:        # OK/Cancel, warning, Cancel is the default
                return False
        self.closing = True
        _remember_place(self.hwnd)
        return True

    def run(self):
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        self.window = webview.create_window(TITLE, html=_starting_page(), js_api=_Api(self), width=1400, height=850, min_size=(720, 520),
                                            background_color="#0f0f0e", text_select=True, zoomable=True, minimized=self.minimised)
        self.window.events.shown += self._on_shown
        self.window.events.closing += self._on_closing
        try:
            webview.start(private_mode=False, storage_path=STORAGE, icon=ICON)
        finally:
            self.closing = True
            self.server.stop()


class _Api:
    """What the pages in the window may call."""

    def __init__(self, app: App):
        self._app = app

    def start_again(self):
        self._app.start_again()


class _PLACEMENT(ctypes.Structure):
    _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT), ("min", wintypes.POINT), ("max", wintypes.POINT), ("normal", wintypes.RECT)]


def _remember_place(hwnd):
    place = _PLACEMENT(length=ctypes.sizeof(_PLACEMENT))
    if _user32.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(place)):
        r = place.normal
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump({"rect": [r.left, r.top, r.right, r.bottom], "maximized": place.showCmd == 3 or (place.showCmd == 2 and bool(place.flags & 2))}, f)
        except OSError:
            pass


def _restore_place(hwnd, minimised=False):
    maximized = False
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        rect = wintypes.RECT(*[int(v) for v in saved["rect"]])
        maximized = bool(saved.get("maximized"))
        if not _user32.MonitorFromRect(ctypes.byref(rect), 0) or rect.right - rect.left < 300:
            raise ValueError("that screen isn't connected now")
    except (OSError, ValueError, KeyError, TypeError):
        # The first time: centred, and never bigger than the screen
        area = wintypes.RECT()
        _user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0)
        scale = _user32.GetDpiForWindow(wintypes.HWND(hwnd)) / 96
        room_w, room_h = area.right - area.left, area.bottom - area.top
        w, h = min(int(1400 * scale), int(room_w * 0.9)), min(int(850 * scale), int(room_h * 0.92))
        x, y = (room_w - w) // 2, (room_h - h) // 2             # placements count from the work area's corner
        rect = wintypes.RECT(x, y, x + w, y + h)
    # 7: minimised without taking the focus; flag 2: maximised once it is opened from there
    place = _PLACEMENT(length=ctypes.sizeof(_PLACEMENT), flags=2 if maximized else 0, showCmd=7 if minimised else 3 if maximized else 1, normal=rect)
    _user32.SetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(place))


# ── One at a time ──────────────────────────────────────────────────────────

def _open_window():
    """The window of a JARVIS that is already open, or None."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if _user32.GetPropW(hwnd, MARK) and _user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return not found

    _user32.EnumWindows(visit, 0)
    return found[0] if found else None


def _claim() -> bool:
    """True if this is the only one. Opening him twice brings the open window forward; opening him while
    the last one is still shutting down waits for it."""
    mutex = _kernel32.CreateMutexW(None, False, f"Local\\{MARK}")
    _claim.mutex = mutex                        # held until the process ends
    deadline = time.time() + STOP_SECONDS + 8
    while time.time() < deadline:
        if _kernel32.WaitForSingleObject(mutex, 250) in (0, 0x80):      # ours, or its owner crashed
            return True
        hwnd = _open_window()
        if hwnd and "--minimised" in sys.argv:
            return False                        # Windows starting him, and he is already here: leave the window alone
        if hwnd:
            if _user32.IsIconic(wintypes.HWND(hwnd)):
                _user32.ShowWindow(wintypes.HWND(hwnd), 9)
            _user32.SetForegroundWindow(wintypes.HWND(hwnd))
            return False
    return False


def main() -> int:
    if sys.stdout is None:                      # started by pythonw: no console to print to
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
        sys.stdout = sys.stderr = open(os.path.join(ROOT, "logs", "app.log"), "a", encoding="utf-8", errors="replace", buffering=1)
        print(f"\n--- {time.strftime('%d %b %Y %H:%M:%S')}")
    os.chdir(ROOT)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    if not _claim():
        return 0
    App(minimised="--minimised" in sys.argv).run()
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)              # WebView2 can keep threads alive; the window is gone and the server is off
