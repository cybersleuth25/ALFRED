"""
The terminal: run a PowerShell command, and keep an eye on the slow ones.

A command gets WAIT_SECONDS to finish. If it is still going (npm install, a build, a download) it
carries on in the background as a numbered job, the conversation moves on, and he says so when it
is done. Nothing here decides whether a command is allowed: that is core_tools.execute_tool.
"""

import base64
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from tools import folders

WAIT_SECONDS = float(os.getenv("ALFRED_TERMINAL_WAIT", "20"))
JOB_LIMIT_SECONDS = 60 * 60
HEAD_CHARS, TAIL_CHARS = 1000, 2200      # errors and totals are at the end, so the tail gets more

JOBS_DIR = Path(__file__).resolve().parent.parent / "Alfred_Workspace" / "jobs"
_RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r(?!\n)")

_jobs = {}
_jobs_lock = threading.Lock()
_job_seq = 0
_last_folder = (None, 0.0)               # where the last command ran, so "now run the tests" stays put


class _Job:
    def __init__(self, number, command, folder, process, log, purpose=""):
        self.purpose = purpose.strip().rstrip(".")
        self.number, self.command, self.folder = number, command, folder
        self.process, self.log = process, log
        self.started = time.time()
        self.finished = None
        self.stopped = False
        self.announce = False            # True once the caller has stopped waiting for it

    @property
    def running(self):
        return self.finished is None

    def output(self) -> str:
        try:
            return self.log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


def _shell() -> list:
    pwsh = shutil.which("pwsh")
    if pwsh:
        return [pwsh, "-NoLogo", "-NoProfile"]
    # Windows PowerShell blocks .ps1 shims such as npm's by default; this applies to this process only
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "RemoteSigned"]


def _child_env() -> dict:
    """The environment without his own API keys: load_dotenv puts them in os.environ, and a
    project's build script has no business seeing them."""
    env = dict(os.environ)
    try:
        from dotenv import dotenv_values
        for name in dotenv_values(Path(__file__).resolve().parent.parent / ".env"):
            if re.search(r"KEY|TOKEN|SECRET|PASSWORD|CLIENT_ID|USER_ID", name, re.IGNORECASE):
                env.pop(name, None)
    except Exception:
        pass
    env.update(NO_COLOR="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    # He runs inside a virtualenv; commands should see the user's own Python, as in their terminal
    venv = env.pop("VIRTUAL_ENV", None)
    if venv:
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep) if not p.lower().startswith(venv.lower()))
    return env


def _encode(command: str) -> str:
    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';"
        "if($PSStyle){$PSStyle.OutputRendering='PlainText'}\n"
        f"{command}\n"
        "$ok=$?;if($LASTEXITCODE){exit $LASTEXITCODE};if(-not $ok){exit 1}")
    return base64.b64encode(script.encode("utf-16-le")).decode()


def tidy(text: str) -> str:
    """Terminal output as something a model can read: no colour codes, the middle cut if long."""
    text = _RE_ANSI.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > HEAD_CHARS + TAIL_CHARS + 60:
        cut = len(text) - HEAD_CHARS - TAIL_CHARS
        text = f"{text[:HEAD_CHARS]}\n... [{cut} characters left out] ...\n{text[-TAIL_CHARS:]}"
    return text


def _kill_tree(pid: int):
    import psutil
    try:
        parent = psutil.Process(pid)
        victims = parent.children(recursive=True) + [parent]
    except psutil.Error:
        return
    for p in victims:
        try:
            p.kill()
        except psutil.Error:
            pass


def _watch(job: _Job):
    try:
        job.process.wait(timeout=JOB_LIMIT_SECONDS)
    except subprocess.TimeoutExpired:
        job.stopped = True
        _kill_tree(job.process.pid)
        job.process.wait()
    with _jobs_lock:
        job.finished = time.time()
        announce = job.announce and not job.stopped
    if announce:
        ok = job.process.returncode == 0
        minutes = (job.finished - job.started) / 60
        took = f"{minutes:.0f} minutes" if minutes >= 1.5 else f"{job.finished - job.started:.0f} seconds"
        what = job.purpose or _short(job.command)
        _announce(f"That's finished: {what}. It took {took}." if ok
                  else f"That didn't work: {what}. Ask me what went wrong and I'll look at the output.")


def _short(command: str) -> str:
    """The part of a command worth saying aloud: "npm install", not its arguments."""
    words = re.split(r"[;|&\n]", command.strip())[0].split()
    return " ".join(w for w in words[:3] if not w.startswith("-") and "\\" not in w and "/" not in w) or "That command"


def _announce(text: str):
    try:
        import shared
        shared.push_reminder(text)
        for _ in range(60):              # don't talk over him or the user
            if shared.current_state in ("idle", "listening"):
                break
            time.sleep(1)
        shared.safe_speak(text)
    except Exception as e:
        print(f"[Terminal] Could not announce: {e}")


def _prune_logs():
    try:
        for old in sorted(JOBS_DIR.glob("job_*.log"), key=lambda p: p.stat().st_mtime)[:-30]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def working_folder(cwd: str = ""):
    """(folder, error) for a command: the one named, else where the last command ran, else home."""
    if cwd and cwd.strip():
        found = folders.resolve(cwd)
        return (found, None) if found else (None, f"Error: I can't find a folder called '{cwd}'.{folders.suggest(cwd)}")
    path, when = _last_folder
    if path and time.time() - when < 15 * 60 and Path(path).is_dir():
        return Path(path), None
    return Path.home(), None


def run_terminal_command(command: str, cwd: str = "", purpose: str = "", window: bool = False) -> str:
    """Run a PowerShell command on this PC and return its output. For anything no other tool does: git, npm, python, winget installs, builds, tests, Windows settings, zip files. Slow commands carry on in the background.

    command: PowerShell; put paths in quotes, never needs input
    cwd: project name, folder name or full path to run it in
    purpose: what it does, as a short phrase starting with a verb: "install VLC"
    window: true only if the user asked to see it in a terminal window; its output can then not be read
    """
    global _last_folder, _job_seq
    from tools.developer_tools import _is_blocked_command
    if _is_blocked_command(command):
        return f"Error: '{command}' was blocked: it could wipe a drive, Windows or the user's profile."
    folder, error = working_folder(cwd)
    if error:
        return error
    _last_folder = (str(folder), time.time())
    try:
        if window:
            subprocess.Popen(_shell() + ["-NoExit", "-Command", command], cwd=str(folder), env=_child_env(),
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
            return f"Opened a terminal in {folder} running: {command}"
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        _prune_logs()
        with _jobs_lock:
            _job_seq += 1
            number = _job_seq
        log = JOBS_DIR / f"job_{os.getpid()}_{number}.log"
        with open(log, "wb") as sink:
            process = subprocess.Popen(
                _shell() + ["-NonInteractive", "-OutputFormat", "Text", "-EncodedCommand", _encode(command)], cwd=str(folder), env=_child_env(),
                stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as e:
        return f"Error: couldn't start the command: {e}"
    job = _Job(number, command, folder, process, log, purpose)
    with _jobs_lock:
        _jobs[number] = job
        for old in [n for n, j in _jobs.items() if not j.running][:-10]:
            del _jobs[old]
    watcher = threading.Thread(target=_watch, args=(job,), daemon=True, name=f"terminal-job-{number}")
    watcher.start()
    watcher.join(WAIT_SECONDS)
    with _jobs_lock:
        if job.running:
            job.announce = True
    if job.running:
        return (f"STILL RUNNING in the background as job {number} (in {folder}). The user will be told when it finishes; "
                f"don't wait for it. Output so far:\n{tidy(job.output()) or '(nothing yet)'}")
    return _report(job)


def _report(job: _Job) -> str:
    code = job.process.returncode
    state = "stopped" if job.stopped else "finished" if code == 0 else f"FAILED with exit code {code}"
    return f"{state} in {job.finished - job.started:.1f}s, folder {job.folder}\n{tidy(job.output()) or '(no output)'}"


def background_jobs(action: str = "check", job: int = 0) -> str:
    """Check or stop a terminal command that is still running in the background.

    action: check or stop
    job: job number, 0 for the latest
    """
    with _jobs_lock:
        target = _jobs.get(int(job or 0)) or (list(_jobs.values())[-1] if _jobs and not job else None)
    if target is None:
        return "No terminal commands have been run yet." if not _jobs else f"There is no job {job}."
    if str(action).lower().startswith(("stop", "kill", "cancel", "end")):
        if not target.running:
            return f"Job {target.number} had already ended. {_report(target)}"
        target.stopped = True
        _kill_tree(target.process.pid)
        return f"Stopped job {target.number}: {target.command}"
    if target.running:
        return (f"Job {target.number} ({target.command}) has been running for {time.time() - target.started:.0f}s. "
                f"Output so far:\n{tidy(target.output()) or '(nothing yet)'}")
    return f"Job {target.number} ({target.command}) {_report(target)}"


def running_jobs() -> list:
    with _jobs_lock:
        return [j for j in _jobs.values() if j.running]
