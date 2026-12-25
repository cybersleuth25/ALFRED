"""
Apps, windows and the state of the machine.

Opening anything by the name a person would use, closing it the polite way (so it can ask about
unsaved work), arranging windows, and answering "what's eating my RAM" in one go.
"""

import ctypes
import difflib
import json
import os
import re
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

import psutil

from tools import file_tools, folders

_user32 = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi
_user32.GetForegroundWindow.restype = wintypes.HWND
_INDEX_FILE = folders.WORKSPACE / "app_index.json"
_NO_WINDOW = subprocess.CREATE_NO_WINDOW

# What people call things -> what Windows calls them (process names without .exe, app list names)
_PROCESS_ALIASES = {
    "vs code": "code", "vscode": "code", "visual studio code": "code", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
    "word": "winword", "powerpoint": "powerpnt", "file explorer": "explorer", "files": "explorer", "terminal": "windowsterminal",
    "command prompt": "cmd", "task manager": "taskmgr", "calculator": "calculatorapp", "antigravity": "antigravity", "whatsapp": "whatsapp.root",
}
_APP_ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code", "chrome": "google chrome", "edge": "microsoft edge",
    "antygravity": "antigravity", "spotifi": "spotify", "files": "file explorer", "explorer": "file explorer", "cmd": "command prompt",
    "store": "microsoft store", "calc": "calculator", "photos": "photos", "task manager": "task manager",
}
_WEB_APPS = {"chatgpt": "https://chatgpt.com", "chat gpt": "https://chatgpt.com", "claude": "https://claude.ai", "claude ai": "https://claude.ai",
             "claud": "https://claude.ai", "youtube": "https://youtube.com", "gmail": "https://mail.google.com", "github": "https://github.com",
             "google": "https://google.com", "instagram": "https://instagram.com", "linkedin": "https://linkedin.com", "netflix": "https://netflix.com",
             "google drive": "https://drive.google.com", "google docs": "https://docs.google.com", "twitter": "https://x.com", "reddit": "https://reddit.com"}
_SETTINGS = {"settings": "ms-settings:", "wifi settings": "ms-settings:network-wifi", "bluetooth settings": "ms-settings:bluetooth",
             "display settings": "ms-settings:display", "sound settings": "ms-settings:sound", "windows update": "ms-settings:windowsupdate",
             "battery settings": "ms-settings:batterysaver", "storage settings": "ms-settings:storagesense", "app settings": "ms-settings:appsfeatures",
             "notification settings": "ms-settings:notifications", "task manager": "taskmgr", "control panel": "control",
             "recycle bin": "shell:RecycleBinFolder", "startup folder": "shell:startup"}
# A file of one of these types is a program: opening it runs it
RUNNABLE = {".exe", ".msi", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".lnk", ".url", ".reg",
            ".jar", ".msix", ".appx", ".appinstaller", ".pif", ".cpl", ".msc", ".py", ".pyw", ".application", ".settingcontent-ms", ".chm", ".iso", ".img", ".vhd"}
_NEVER_CLOSE = {"explorer", "dwm", "csrss", "winlogon", "wininit", "services", "lsass", "svchost", "system", "smss", "registry", "fontdrvhost",
                "sihost", "ctfmon", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "securityhealthservice", "msmpeng"}


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _tidy_name(name: str) -> str:
    text = re.sub(r"^(?:the|my|up)\s+", "", (name or "").lower().strip(" .?!\"'"))
    return re.sub(r"\s+(?:app|application|window|windows|program|browser)$", "", text).strip()


# ── Installed apps ─────────────────────────────────────────────────────────

_apps, _apps_lock = {}, threading.Lock()


def _load_apps(wait: bool = True) -> dict:
    """{lower-case name: AppID} for everything in the Start menu. Read from disk, refreshed daily."""
    global _apps
    if _apps:
        return _apps
    try:
        saved = json.loads(_INDEX_FILE.read_text(encoding="utf-8"))
        _apps = saved["apps"]
        if time.time() - saved["at"] > 86400:
            threading.Thread(target=_scan_apps, daemon=True).start()
        return _apps
    except (OSError, ValueError, KeyError):
        pass
    if wait:
        _scan_apps()
    else:
        threading.Thread(target=_scan_apps, daemon=True).start()
    return _apps


def _scan_apps():
    global _apps
    with _apps_lock:
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                                 capture_output=True, timeout=20, creationflags=_NO_WINDOW).stdout.decode("utf-8", "replace")
            found = {a["Name"].lower(): a["AppID"] for a in json.loads(out) if a.get("Name") and not re.search(r"uninstall|readme|release notes", a["Name"], re.I)}
            if found:
                _apps = found
                _INDEX_FILE.write_text(json.dumps({"at": time.time(), "apps": found}, indent=0), encoding="utf-8")
        except Exception as e:
            print(f"[Apps] Could not list installed apps: {e}")


def warm():
    _load_apps(wait=False)


def find_app(name: str):
    """(display name, AppID) of the installed app meant, or None."""
    low = _tidy_name(name)
    low = _APP_ALIASES.get(low, low)
    want = _squash(low)
    if not want:
        return None
    apps = _load_apps()
    names = sorted(apps, key=len)
    for test in (lambda n: _squash(n) == want, lambda n: len(want) >= 3 and _squash(n).startswith(want),
                 lambda n: len(want) >= 3 and all(w in n.split() for w in low.split()), lambda n: len(want) >= 5 and want in _squash(n)):
        hit = next((n for n in names if test(n)), None)
        if hit:
            return hit, apps[hit]
    close = difflib.get_close_matches(want, [_squash(n) for n in names], n=1, cutoff=0.82)
    hit = next((n for n in names if close and _squash(n) == close[0]), None)
    return (hit, apps[hit]) if hit else None


def _code_exe():
    for p in (r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe", r"%PROGRAMFILES%\Microsoft VS Code\Code.exe"):
        full = os.path.expandvars(p)
        if os.path.exists(full):
            return full
    return None


def _is_url(text: str) -> bool:
    return bool(re.match(r"^https?://\S+$", text, re.I) or re.fullmatch(r"(?:[\w-]+\.)+(?:com|org|net|in|io|dev|ai|app|co|edu|gov|me|tv)(?:/\S*)?", text, re.I))


def is_runnable_file(target: str) -> bool:
    """True if opening this would run a program file (rather than an installed app or a document)."""
    text = str(target or "").strip().strip("\"'")
    if os.path.splitext(text)[1].lower() in RUNNABLE:
        return True
    if re.fullmatch(r"#?\d{1,2}", text) or "\\" in text or "/" in text:
        p = file_tools.locate(text) if not _is_url(text) else None
        return bool(p) and p.suffix.lower() in RUNNABLE
    return False


def open_item(target: str, app: str = "") -> str:
    """Open an app, website, folder, project or file.

    target: app name, web address, folder or project name, file path, or a number from the last file list
    app: optional app to open it with, e.g. target "intazaam project", app "vs code"
    """
    text = str(target or "").strip().strip("\"'").rstrip(".")
    if not text:
        return "Error: open what?"
    low = _tidy_name(text)
    if app and app.strip():
        return _open_with(text, app)
    try:
        if _is_url(text):
            import webbrowser
            webbrowser.open(text if "://" in text else f"https://{text}")
            return f"Opened {text} in the browser."
        if low in _SETTINGS:
            os.startfile(_SETTINGS[low])
            return f"Opened {low}."
        explicit = bool(re.search(r"[\\/]|^#?\d{1,2}$", text)) or bool(re.search(r"\.\w{1,5}$", text))
        if not explicit:
            # "downloads" and "my intazaam project" are folders; a bare app name wins over a folder of the same name
            says_folder = bool(re.search(r"\b(?:folder|directory|project|repo)\b", text, re.I)) or folders.known(folders._clean(text).lower())
            folder = folders.resolve(text) if says_folder else None
            if folder:
                os.startfile(str(folder))
                return f"Opened the folder {folder}."
            hit = find_app(text)
            if hit:
                return _launch(*hit)
            if low in _WEB_APPS:
                import webbrowser
                webbrowser.open(_WEB_APPS[low])
                return f"Opened {low} in the browser."
        path = file_tools.locate(text) or folders.resolve(text)
        if path:
            os.startfile(str(path))
            return f"Opened {path}."
    except OSError as e:
        return f"Error: couldn't open {text}: {e.strerror or e}"
    near = difflib.get_close_matches(low, list(_load_apps()), n=3, cutoff=0.6)
    return f"Error: there's no app, folder or file called '{text}'." + (f" Closest: {', '.join(near)}." if near else "")


def _launch(name: str, app_id: str) -> str:
    # Chrome and Edge only allow tab control if they were started with this port. If one is already
    # open it stays as it is: this used to force-close every browser window to switch the port on.
    ports = {"google chrome": ("chrome", 9223), "microsoft edge": ("msedge", 9222), "brave": ("brave", 9224)}
    if name in ports and not _running(ports[name][0]):
        try:
            os.startfile(ports[name][0], arguments=f"--remote-debugging-port={ports[name][1]}")
            return f"Opened {name.title()}."
        except OSError:
            pass
    os.startfile(f"shell:AppsFolder\\{app_id}")
    return f"Opened {name.title()}."


def _open_with(target: str, app: str) -> str:
    path = folders.resolve(target) or file_tools.locate(target)
    if path is None:
        return f"Error: I can't find '{target}'.{folders.suggest(target)}"
    tool = _APP_ALIASES.get(_tidy_name(app), _tidy_name(app))
    try:
        if tool == "visual studio code" and _code_exe():
            subprocess.Popen([_code_exe(), str(path)], creationflags=_NO_WINDOW)
        elif tool in ("terminal", "command prompt", "powershell", "windows terminal"):
            from tools import terminal_tools
            where = path if path.is_dir() else path.parent
            subprocess.Popen(terminal_tools._shell() + ["-NoExit"], cwd=str(where), env=terminal_tools._child_env(),
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
        elif tool == "file explorer":
            os.startfile(str(path if path.is_dir() else path.parent))
        else:
            exe = {"notepad": "notepad.exe", "cursor": os.path.expandvars(r"%LOCALAPPDATA%\Programs\cursor\Cursor.exe"),
                   "antigravity": os.path.expandvars(r"%LOCALAPPDATA%\Programs\Antigravity IDE\Antigravity IDE.exe")}.get(tool)
            if not exe or (os.path.isabs(exe) and not os.path.exists(exe)):
                return f"Error: I don't know how to open things with {app}. I can open {path.name} in its usual app."
            subprocess.Popen([exe, str(path)])
    except OSError as e:
        return f"Error: couldn't open {path.name} with {app}: {e.strerror or e}"
    return f"Opened {path} in {app}."


# ── Windows ────────────────────────────────────────────────────────────────

class _Win:
    __slots__ = ("hwnd", "title", "process", "pid")

    def __init__(self, hwnd, title, process, pid):
        self.hwnd, self.title, self.process, self.pid = hwnd, title, process, pid

    @property
    def label(self):
        return self.title if len(self.title) <= 70 else self.title[:67] + "..."


def list_windows() -> list:
    """Every window the user would see on the taskbar, front to back."""
    out, names = [], {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not _user32.IsWindowVisible(hwnd) or _user32.GetWindow(hwnd, 4):       # 4 = GW_OWNER: a dialog of another window
            return True
        n = _user32.GetWindowTextLengthW(hwnd)
        if not n or _user32.GetWindowLongW(hwnd, -20) & 0x80:                    # WS_EX_TOOLWINDOW
            return True
        cloaked = ctypes.c_int()
        _dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, buf, n + 1)
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in names:
            try:
                names[pid.value] = os.path.splitext(psutil.Process(pid.value).name())[0].lower()
            except psutil.Error:
                names[pid.value] = ""
        if buf.value != "Program Manager":
            out.append(_Win(hwnd, buf.value, names[pid.value], pid.value))
        return True

    _user32.EnumWindows(visit, 0)
    return out


def _is_own(w: _Win) -> bool:
    """His own console, notch and butler windows."""
    return w.pid == os.getpid() or bool(re.fullmatch(r"(?:Alfred|Jarvis|Friday|Alfred Butler Renderer|Alfred Notch)(?: - .*)?", w.title.strip(), re.I))


def find_windows(name: str, by_title: bool = True) -> list:
    """by_title=False: only that app's own windows, never a page that happens to have the word in its title."""
    low = _tidy_name(name)
    if not low or low in ("this", "current", "it", "active", "front"):
        front = _user32.GetForegroundWindow()
        mine = [w for w in list_windows() if not _is_own(w)]
        return [w for w in mine if w.hwnd == front] or mine[:1]
    process, want = _PROCESS_ALIASES.get(low, low), _squash(low)
    windows = [w for w in list_windows() if not _is_own(w)]
    # By program first; only then by what the title says, so "close chrome" can't close a page about Chrome
    return ([w for w in windows if _squash(w.process) == _squash(process)]
            or [w for w in windows if want and _squash(re.split(r"\s[-\u2013|]\s", w.title)[-1]) == want]
            or [w for w in windows if by_title and len(want) >= 3 and (_squash(w.process).startswith(want) or want in _squash(w.title))])


def _focus(hwnd) -> bool:
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)
    if _user32.GetForegroundWindow() != hwnd:
        # Windows refuses focus changes from background programs unless a key was just pressed
        _user32.keybd_event(0x87, 0, 0, 0)          # F24: a key nothing uses
        _user32.keybd_event(0x87, 0, 2, 0)
        _user32.SetForegroundWindow(hwnd)
        for _ in range(20):
            if _user32.GetForegroundWindow() == hwnd:
                break
            time.sleep(0.02)
    return _user32.GetForegroundWindow() == hwnd


def bring_him_forward() -> bool:
    """His own window, in front of whatever is there. False when it isn't open (or is hidden in the tray)."""
    for w in list_windows():
        if w.title.strip().lower() in ("jarvis", "alfred", "friday"):
            return _focus(w.hwnd)
    return False


def close_him() -> bool:
    """Close his own window, which turns everything off. False when he isn't running as an app."""
    _user32.FindWindowW.restype = wintypes.HWND
    hwnd = _user32.FindWindowW(None, "JARVIS")
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    try:
        import psutil
        if not any("jarvis_app.py" in part for part in psutil.Process(pid.value).cmdline()):
            return False
    except Exception:
        return False
    return bool(_user32.PostMessageW(wintypes.HWND(hwnd), 0x0010, 0, 0))


def _place(hwnd, side: str):
    """Fill the left or right half of the window's screen, allowing for Windows' invisible borders."""
    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.GetMonitorInfoW(wintypes.HMONITOR(_user32.MonitorFromWindow(hwnd, 2)), ctypes.byref(info))
    work = info.rcWork
    _user32.ShowWindow(hwnd, 9)
    outer, inner = wintypes.RECT(), wintypes.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(outer))
    _dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(inner), ctypes.sizeof(inner))
    l, r, b = inner.left - outer.left, outer.right - inner.right, outer.bottom - inner.bottom
    half = (work.right - work.left) // 2
    x = work.left if side == "left" else work.left + half
    _user32.SetWindowPos(hwnd, 0, x - l, work.top, half + l + r, work.bottom - work.top + b, 0x0014)


def manage_window(action: str, app: str = "") -> str:
    """See and arrange windows.

    action: list, focus, minimize, maximize, restore, left, right, or show_desktop
    app: which app or window title; empty for the one in front
    """
    act = re.sub(r"[\s-]+", "_", str(action or "").lower().strip())
    if act in ("list", "windows", "show", "all"):
        windows = [w for w in list_windows() if not _is_own(w)]
        return "Open windows, front first:\n" + "\n".join(f"- {w.process}: {w.label}" for w in windows[:20]) if windows else "No windows are open."
    if act in ("show_desktop", "minimize_all", "minimise_all", "desktop") or (act.startswith("minimi") and _tidy_name(app) in ("everything", "all", "all windows")):
        done = 0
        for w in list_windows():
            if not _is_own(w) and not _user32.IsIconic(w.hwnd):
                _user32.ShowWindowAsync(w.hwnd, 6)
                done += 1
        return f"Minimised {done} window{'s' if done != 1 else ''}."
    found = find_windows(app)
    if not found:
        return f"Error: no open window matches '{app}'. Open: {', '.join(sorted({w.process for w in list_windows() if not _is_own(w)})) or 'none'}."
    w = found[0]
    if act in ("focus", "switch", "bring", "front", "activate", "open"):
        return f"{w.label} is in front." if _focus(w.hwnd) else f"Error: Windows wouldn't bring {w.label} to the front."
    if act.startswith("minimi"):
        for each in (found if app else found[:1]):
            _user32.ShowWindowAsync(each.hwnd, 6)
        return f"Minimised {w.label if len(found) == 1 else app}."
    if act.startswith("maximi") or act in ("full", "fullscreen"):
        _user32.ShowWindowAsync(w.hwnd, 3)
        _focus(w.hwnd)
        return f"Maximised {w.label}."
    if act == "restore":
        _user32.ShowWindowAsync(w.hwnd, 9)
        return f"Restored {w.label}."
    if act in ("left", "right", "snap_left", "snap_right"):
        side = "left" if "left" in act else "right"
        _place(w.hwnd, side)
        _focus(w.hwnd)
        return f"{w.label} is on the {side} half."
    return f"Error: I can't '{action}' a window. Use list, focus, minimize, maximize, restore, left, right or show_desktop."


def close_app(name: str, force: bool = False) -> str:
    """Close an app or window politely, so it can ask about unsaved work.

    name: app name or window title
    force: true ends it at once and loses unsaved work; only if closing politely failed and the user agrees
    """
    low = _tidy_name(name)
    process = _PROCESS_ALIASES.get(low, low)
    if _squash(process) in {_squash(n) for n in _NEVER_CLOSE} and not (process == "explorer" and not force):
        return f"Error: {name} is part of Windows, so I won't close it."
    # "Close Chrome" with Chrome not open must not close a page in Edge that has Chrome in its title
    found = find_windows(name, by_title=find_app(low) is None)
    if not found:
        background = [p for p, n, _m, _c in processes() if os.path.splitext(n.lower())[0] == process]
        if not background:
            return f"{name} isn't open."
        if not force:
            return f"{name} has no window open; it is only running in the background ({len(background)} processes). Ending it needs force=true."
        found = []
    if force:
        name_of = found[0].process if found else process
        if name_of in _NEVER_CLOSE:
            return f"Error: {name} is part of Windows, so I won't end it."
        if any(_is_own(w) and w.process == name_of for w in list_windows()):
            return f"Error: my own window runs inside {name_of}, so ending it would shut me too. I can close its other windows politely instead."
        ended = 0
        for pid, n, _m, _c in processes():
            if os.path.splitext(n.lower())[0] == name_of and pid != os.getpid():
                try:
                    psutil.Process(pid).kill()
                    ended += 1
                except psutil.Error:
                    pass
        return f"Ended {name} ({ended} processes)." if ended else f"Error: Windows wouldn't let me end {name}."
    for w in found:
        _user32.PostMessageW(w.hwnd, 0x0010, 0, 0)       # WM_CLOSE, the same as clicking the X
    handles = {w.hwnd for w in found}
    for _ in range(20):
        time.sleep(0.1)
        if not any(_user32.IsWindow(h) and _user32.IsWindowVisible(h) for h in handles):
            return f"Closed {name}." if len(found) == 1 else f"Closed {name} ({len(found)} windows)."
    left = [w for w in found if _user32.IsWindow(w.hwnd) and _user32.IsWindowVisible(w.hwnd)]
    _focus(left[0].hwnd)
    return f"{name} is still open: it is probably asking about unsaved work ({left[0].label}). The user should answer it."


# ── The machine ────────────────────────────────────────────────────────────

_FRIENDLY = {"chrome": "Chrome", "msedge": "Edge", "code": "VS Code", "memory compression": "Windows memory compression", "claude": "Claude", "brave": "Brave", "system": "Windows", "msmpeng": "Windows Defender",
             "explorer": "File Explorer", "python": "Python", "node": "Node", "svchost": "Windows services", "dwm": "Windows desktop", "spotify": "Spotify",
             "msedgewebview2": "Edge WebView (used by other apps)", "language_server": "Antigravity's language server"}


def _friendly(process: str) -> str:
    base = os.path.splitext(process or "")[0]
    return _FRIENDLY.get(base.lower(), base)


def _gb(n: float) -> str:
    return f"{n / 1073741824:.1f} GB" if n >= 1073741824 else f"{n / 1048576:.0f} MB"


def processes() -> list:
    """[(pid, name, memory, cpu_seconds)] for every process, in one system call. Asking about each in
    turn took seconds on a busy laptop, which is exactly when someone asks what is slowing it down."""
    ntdll, size = ctypes.windll.ntdll, ctypes.c_ulong(1 << 20)
    for _ in range(6):
        buf = ctypes.create_string_buffer(size.value)
        status = ntdll.NtQuerySystemInformation(5, buf, size, ctypes.byref(size)) & 0xFFFFFFFF
        if status != 0xC0000004:                       # STATUS_INFO_LENGTH_MISMATCH: it grew, ask again
            break
        size.value += 1 << 17
    if status:
        return [(p.pid, p.name(), p.memory_info().rss, sum(p.cpu_times()[:2])) for p in psutil.process_iter()]
    out, at, base = [], 0, ctypes.addressof(buf)
    while True:
        step = ctypes.c_ulong.from_buffer(buf, at).value
        private, user, kernel = (ctypes.c_longlong.from_buffer(buf, at + o).value for o in (8, 40, 48))
        length = ctypes.c_ushort.from_buffer(buf, at + 56).value
        name_at = ctypes.c_void_p.from_buffer(buf, at + 64).value
        pid = ctypes.c_void_p.from_buffer(buf, at + 80).value or 0
        if pid and name_at and base <= name_at < base + len(buf):
            out.append((pid, ctypes.wstring_at(name_at, length // 2), private, (user + kernel) / 1e7))
        if not step:
            return out
        at += step


def _running(process: str) -> bool:
    return any(os.path.splitext(n)[0].lower() == process for _, n, _m, _c in processes())


def _totals(pairs) -> list:
    totals = {}
    for name, value in pairs:
        totals[_friendly(name)] = totals.get(_friendly(name), 0) + value
    return sorted(totals.items(), key=lambda t: -t[1])


def _memory() -> str:
    m = psutil.virtual_memory()
    top = [t for t in _totals((n, mem) for _, n, mem, _c in processes()) if t[0] != _FRIENDLY["memory compression"]][:5]
    return (f"{_gb(m.total - m.available)} of {_gb(m.total)} of memory is in use, {m.percent:.0f}%. "
            "The biggest users are " + ", ".join(f"{n} with {_gb(v)}" for n, v in top[:4]) + ".")


def _cpu() -> str:
    psutil.cpu_percent(None)
    before, t0 = {pid: cpu for pid, _, _m, cpu in processes()}, time.time()
    time.sleep(0.5)
    now, span = processes(), (time.time() - t0) * (psutil.cpu_count() or 1)
    top = [(n, 100 * v / span) for n, v in _totals((n, cpu - before[pid]) for pid, n, _m, cpu in now if pid in before)[:4]]
    top = [t for t in top if t[1] >= 1]
    return f"The processor is {psutil.cpu_percent(None):.0f}% busy" + (", mostly " + ", ".join(f"{n} at {v:.0f}%" for n, v in top) if top else "") + "."


def _disk() -> str:
    parts = []
    for d in psutil.disk_partitions():
        if "fixed" in d.opts or not d.opts:
            try:
                u = psutil.disk_usage(d.mountpoint)
                parts.append(f"{d.device[:2]} has {_gb(u.free)} free of {_gb(u.total)}")
            except OSError:
                pass
    return "; ".join(parts).replace("C: has", "The C drive has").replace("D: has", "the D drive has") + "."


def _network() -> str:
    import socket
    ip = ""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))              # picks the outgoing adapter; nothing is sent
            ip = s.getsockname()[0]
    except OSError:
        return "This laptop isn't connected to a network."
    wifi = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=5, creationflags=_NO_WINDOW).stdout.decode("utf-8", "replace")
    ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", wifi, re.M)
    signal = re.search(r"^\s*Signal\s*:\s*(\d+%)", wifi, re.M)
    return f"The local IP address is {ip}" + (f", on Wi-Fi {ssid.group(1).strip()}" if ssid else "") + (f" at {signal.group(1)} signal" if signal else "") + "."


def _battery() -> str:
    b = psutil.sensors_battery()
    return "No battery." if b is None else f"The battery is at {b.percent:.0f}%, {'plugged in' if b.power_plugged else 'on battery'}."


def _uptime() -> str:
    s = time.time() - psutil.boot_time()
    return f"It has been on for {int(s // 86400)} days {int(s % 86400 // 3600)} hours." if s > 86400 else f"It has been on for {int(s // 3600)} hours {int(s % 3600 // 60)} minutes."


def _port(number: int) -> str:
    owners = set()
    for c in psutil.net_connections("inet"):
        if c.laddr and c.laddr.port == number and c.status == psutil.CONN_LISTEN and c.pid:
            try:
                p = psutil.Process(c.pid)
                owners.add(f"{p.name()} (pid {c.pid}): {' '.join(p.cmdline())[:140]}")
            except psutil.Error:
                owners.add(f"pid {c.pid}")
    return f"Port {number} is used by " + "; ".join(owners) if owners else f"Nothing is listening on port {number}."


def system_status(about: str = "overview", port: int = 0) -> str:
    """What this laptop is doing: memory and CPU use and which apps cause it, free storage, network, battery.

    about: overview, memory, cpu, storage, network, battery or uptime
    port: a port number, to see which program is using it
    """
    if port:
        return _port(int(port))
    low = str(about or "").lower()
    if re.search(r"mem|ram", low):
        return _memory()
    if re.search(r"cpu|process|slow|busy|hot|heat|temp", low):
        return f"{_cpu()} {_memory()}" + (" I can't read its temperature." if re.search(r"hot|heat|temp", low) else "")
    if re.search(r"stor|disk|space|drive", low):
        return _disk()
    if re.search(r"net|wi-?fi|ip|internet", low):
        return _network()
    if "batt" in low or "charg" in low:
        return _battery()
    if "up" in low and "time" in low:
        return _uptime()
    return " ".join((_cpu(), _memory(), _disk(), _battery(), _uptime()))
