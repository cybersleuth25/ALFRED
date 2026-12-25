"""
"Show me the project": start it and open it in the browser.
===========================================================

A folder of code is nothing to look at. This finds how a project is started (its own dev or start script, a plain
index.html, or Django), starts it where only this PC is asked for it, waits until a page answers and opens that.

Work by Claude Code that isn't in the project yet is shown from a copy of its copy, so that looking at it changes
nothing. Only one project is shown at a time, and all of it stops when he is closed.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from tools import coding_jobs, folders, terminal_tools

PLACES = ("", "frontend", "client", "web", "app", "packages/frontend", "packages/web", "apps/web", "site")
WAIT_SECONDS = 90
_LEAVE_OUT = {".git", "node_modules", "venv", ".venv", "__pycache__", ".next", ".cache", ".turbo"}
_RE_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0):(\d{2,5})")

_lock = threading.RLock()
_shown = None           # what is being shown: {"name", "source", "process", "url", "state", "log", "changes"}


# ── How a project is started ──

def _way_to_start(folder: Path):
    """(folder to start it in, kind, detail) or None. Kinds: script, page, django."""
    for place in PLACES:
        here = folder / place if place else folder
        if not here.is_dir():
            continue
        package = here / "package.json"
        if package.is_file():
            try:
                scripts = json.loads(package.read_text(encoding="utf-8-sig")).get("scripts") or {}
            except (OSError, ValueError, AttributeError):
                scripts = {}
            script = next((s for s in ("dev", "start") if isinstance(scripts.get(s), str)), None)
            if script and not re.search(r"\belectron\b|\bexpo\b|\breact-native\b", scripts[script]):
                return here, "script", script
        if (here / "index.html").is_file():
            return here, "page", None
    for place in ("", "backend", "server"):
        here = folder / place if place else folder
        if (here / "manage.py").is_file():
            for env in (here / "venv", here / ".venv", folder / "venv", folder / ".venv"):
                python = env / "Scripts" / "python.exe"
                if python.is_file():
                    return here, "django", str(python)
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _needs_packages(here: Path, root: Path) -> bool:
    try:
        package = json.loads((here / "package.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    if not (package.get("dependencies") or package.get("devDependencies")):
        return False
    return not any((p / "node_modules").is_dir() for p in (here, root))


# ── Claude Code's copy ──

def _link(source, target):
    try:
        os.link(source, target)
    except FileExistsError:
        pass
    except OSError:
        shutil.copy2(source, target)


def _link_tree(source: Path, target: Path):
    """The same files under a second name, folder by folder; eight at a time, as a project has tens of thousands."""
    from concurrent.futures import ThreadPoolExecutor
    pairs = []
    for at, inside, files in os.walk(source, followlinks=True):
        inside[:] = [n for n in inside if n not in (".vite", ".cache")]
        here = target / os.path.relpath(at, source)
        here.mkdir(parents=True, exist_ok=True)
        pairs.append((at, here, files))
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda p: [_link(os.path.join(p[0], n), os.path.join(p[1], n)) for n in p[2]], pairs, chunksize=16))


def _copy_to_look_at(job: dict) -> Path:
    """What Claude Code has made so far, with the installed packages and settings of the user's own checkout."""
    source, project = Path(job["copy"]), Path(job["project"])
    target = coding_jobs.JOBS_DIR / "shown" / f"{job['number']}-{int(time.time())}"
    shutil.copytree(source, target, ignore=lambda _, names: [n for n in names if n in _LEAVE_OUT])
    for place in PLACES:
        theirs, here = project / place, target / place
        if not here.is_dir():
            continue
        for env in theirs.glob(".env*"):
            if env.is_file() and not (here / env.name).exists():
                shutil.copy2(env, here / env.name)
        if (theirs / "node_modules").is_dir() and _same_packages(theirs, here):
            # Linked file by file: quick, and deleting this copy later leaves the originals alone
            _link_tree(theirs / "node_modules", here / "node_modules")
    return target


def _same_packages(a: Path, b: Path) -> bool:
    def wanted(folder):
        try:
            package = json.loads((folder / "package.json").read_text(encoding="utf-8-sig"))
            return package.get("dependencies"), package.get("devDependencies")
        except (OSError, ValueError, AttributeError):
            return None
    return wanted(a) == wanted(b)


def _clear_copies():
    for old in (coding_jobs.JOBS_DIR / "shown").glob("*"):
        if _shown is None or str(old) != _shown.get("copy"):
            shutil.rmtree(old, ignore_errors=True)


def _is_big(project: Path) -> bool:
    """Enough installed packages that copying them takes a while."""
    try:
        return any(len(os.listdir(project / p / "node_modules")) > 40 for p in PLACES if (project / p / "node_modules").is_dir())
    except OSError:
        return False


# ── Starting it and waiting for a page ──

def _env() -> dict:
    env = terminal_tools._child_env()
    env.update(PORT=str(_free_port()), BROWSER="none", NEXT_TELEMETRY_DISABLED="1")
    env.pop("HOST", None)
    return env


def _command(kind: str, detail, env: dict) -> list:
    if kind == "script":
        # npm is a .cmd; the script's name is one of two words from _way_to_start, never something said
        return ["cmd.exe", "/d", "/c", "npm", "run", detail]
    if kind == "django":
        return [detail, "manage.py", "runserver", f"127.0.0.1:{env['PORT']}"]
    return [sys.executable, "-m", "http.server", env["PORT"], "--bind", "127.0.0.1"]


def _ports(process) -> list:
    """The ports that it, or anything it started, listens on."""
    import psutil
    try:
        family = [psutil.Process(process.pid)]
        family += family[0].children(recursive=True)
    except psutil.Error:
        return []
    found = []
    for p in family:
        try:
            found += [c.laddr.port for c in p.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN]
        except psutil.Error:
            pass
    return list(dict.fromkeys(found))


def _is_page(url: str) -> bool:
    import requests
    try:
        with requests.get(url, timeout=(1, 20), headers={"Accept": "text/html"}, stream=True) as r:
            return r.status_code < 400 and "html" in r.headers.get("content-type", "")
    except requests.RequestException:
        return False


def _output(this: dict) -> str:
    try:
        return terminal_tools._RE_ANSI.sub("", Path(this["log"]).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""


def _find_page(this: dict):
    """The address of the page once it answers; None when it has ended or takes too long."""
    end = time.time() + WAIT_SECONDS
    while time.time() < end and this["state"] == "starting":
        ports = _ports(this["process"])
        said = [int(p) for p in _RE_URL.findall(_output(this))]
        # What it announced comes first; anything it announced but doesn't listen on is somebody else's
        for port in sorted(ports, key=lambda p: said.index(p) if p in said else len(said)):
            if _is_page(f"http://localhost:{port}/"):
                return f"http://localhost:{port}/"
        if this["process"].poll() is not None:
            return None
        time.sleep(0.4)
    return None


def _open(url: str):
    import webbrowser
    webbrowser.open(url)


def _install(this: dict, here: Path, env: dict) -> bool:
    with open(this["log"], "ab") as sink:
        this["process"] = subprocess.Popen(["cmd.exe", "/d", "/c", "npm", "install", "--no-audit", "--no-fund", "--prefer-offline"], cwd=here, env=env,
                                           stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        return this["process"].wait(timeout=300) == 0
    except subprocess.TimeoutExpired:
        terminal_tools._kill_tree(this["process"].pid)
        return False


def _start(this: dict, folder: Path, job):
    name = this["name"]
    try:
        if job:
            folder = _copy_to_look_at(job)
            this["copy"] = str(folder)
        here, kind, detail = _way_to_start(folder)
        env = _env()
        if kind == "script" and job and _needs_packages(here, folder) and not _install(this, here, env):
            return _failed(this, f"I couldn't install what {name} needs, so I can't show it.")
        with _lock:
            if this["state"] != "starting":
                return
            with open(this["log"], "ab") as sink:
                this["process"] = subprocess.Popen(_command(kind, detail, env), cwd=here, env=env, stdin=subprocess.DEVNULL, stdout=sink,
                                                   stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        url = _find_page(this)
        if this["state"] != "starting":
            return
        if url is None:
            print(f"[Show] {name} gave no page. It said: {_output(this)[-600:]}")
            return _failed(this, f"{name} didn't start properly, so there's nothing to show yet. Ask me to find out why.")
        print(f"[Show] {name} is at {url}")
        _open(url)
        with _lock:
            if this["state"] == "starting":
                this.update(url=url, state="shown")
    except Exception as e:
        print(f"[Show] {name}: {e}")
        _failed(this, f"I couldn't start {name}.")


def _failed(this: dict, why: str):
    if this["state"] == "starting":
        this.update(state="failed", why=why)
        _end(this)
        terminal_tools._announce(why)


def _end(this: dict):
    process = this.get("process")
    if process is not None and process.poll() is None:
        terminal_tools._kill_tree(process.pid)


# ── What he can do ──

def show_project(project: str = "", changes: bool = True) -> str:
    """Start one of the user's projects and open it in the browser, so that they can see and try it. Also "run it", "how do I start it", "show me what you made".

    project: the project's name, empty for the one Claude Code worked on last
    changes: true to include Claude Code's changes that aren't in the project yet, false for the project as it is
    """
    global _shown
    wanted = str(project or "").strip()
    folder = (folders.resolve(wanted) or coding_jobs.named_in(wanted)) if wanted else None
    if wanted and folder is None:
        return f"Error: I can't find a project called '{wanted}'.{folders.suggest(wanted)}"
    job = coding_jobs.latest_for(folder)
    if folder is None:
        if job is None:
            return "Error: which project?"
        folder = Path(job["project"])
    waiting = job if job and str(changes).lower() not in ("false", "0", "no") and job["state"] in ("running", "done", "failed", "stopped") \
        and Path(job["copy"]).is_dir() else None
    root = Path(waiting["copy"]) if waiting else folder
    way = _way_to_start(root)
    if way is None:
        return f"Error: {folder.name} has no page I can open. I can open its code in VS Code instead."
    if not waiting and way[1] == "script" and _needs_packages(way[0], root):
        return f"Error: {folder.name} needs its packages installed before it can run. Ask me to install them first."
    with _lock:
        now = _shown
        if now and now["state"] == "shown" and not waiting and now["source"] == str(folder) and now["process"].poll() is None:
            _open(now["url"])
            return f"{folder.name} is already running. I've opened it again."
        stop_showing()
        coding_jobs.JOBS_DIR.mkdir(parents=True, exist_ok=True)
        log = coding_jobs.JOBS_DIR / "shown.log"
        log.write_bytes(b"")
        _shown = {"name": folder.name, "source": str(root), "process": None, "url": None, "state": "starting", "log": str(log), "changes": bool(waiting)}
        _clear_copies()
        threading.Thread(target=_start, args=(_shown, root, waiting), daemon=True, name="show-project").start()
    how = "with Claude Code's changes, which aren't in the project yet" if waiting else ""
    if waiting and waiting["state"] == "running":
        how = "as far as Claude Code has got"
    alone = " Only its screens, though; its server isn't running." if way[0] != root and any((root / b / "manage.py").is_file() for b in ("backend", "server")) else ""
    return f"Starting {folder.name}{', ' + how if how else ''}. It'll open in your browser in {'about half a minute' if waiting and _is_big(folder) else 'a moment'}.{alone}"


def stop_showing() -> str:
    """Stop the project that show_project started."""
    global _shown
    with _lock:
        this, _shown = _shown, None
        if this is None:
            return "Nothing is running."
        was, this["state"] = this["state"], "stopped"
        _end(this)
    return f"I've stopped {this['name']}." if was in ("starting", "shown") else "Nothing is running."


def now_showing():
    this = _shown
    if this is None or this["state"] == "shown" and this["process"].poll() is not None:
        return None
    return {k: this.get(k) for k in ("name", "url", "state", "changes", "why")}
