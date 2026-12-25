"""
Real coding work, handed to Claude Code.
========================================

He can change a line himself. A bug across several files or a new feature is beyond a model that may read 8,000
tokens a minute, so those go to Claude Code, which is installed on this PC and signed in with the user's own plan.

Every job gets its own copy of the project (a git worktree, under ~/.alfred/jobs) on its own branch. The project
itself is not touched until the user says to bring the changes in, and nothing is ever pushed. Claude Code runs with
a fixed set of tools, none of the user's connectors, and nobody to ask: what its own safety check won't allow is
refused. Starting, continuing, bringing in and throwing away all wait for the user's approval (core_tools).
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from tools import folders, terminal_tools

JOBS_DIR = Path.home() / ".alfred" / "jobs"
MAX_RUNNING = 2
LIMIT_SECONDS = float(os.getenv("ALFRED_CLAUDE_MINUTES", "60")) * 60
TOOLS = "Read,Edit,Write,Glob,Grep,Bash,PowerShell,NotebookEdit,WebSearch,Task,TaskStop,Skill"
_PUBLISHING = ("git push", "gh", "npm publish", "vercel", "netlify", "firebase deploy", "supabase db push", "git remote", "git worktree")
NEVER = [f"{shell}({command} *)" for shell in ("Bash", "PowerShell") for command in _PUBLISHING] + ["Bash(git push)", "PowerShell(git push)"]
_BRIEF = """You were started by Alfred, a voice assistant, for a user who is not at the keyboard. Nobody can answer questions: make the sensible choice and say which you made.
You are in a separate copy of the project, on its own branch. The user's own checkout is {project}: never change anything there. Installed packages and .env files are not in this copy; you may install packages here, or run the ones in the user's checkout.
The request was spoken and written down by a machine: a word that makes no sense was probably misheard, so work out from the project what was meant, and say how you read it.
Do what was asked and no more. Run the project's tests or build if it has them. Then commit your work on this branch. Never push, deploy, publish or send anything.
Your last message is read aloud. Begin it with one or two short plain sentences, no markdown and no file paths: what is different for the person using it, and whether you saw it work. No code, file names or technical words in that part. If it isn't finished or you couldn't test it, say that first. Details may follow after an empty line."""

_lock = threading.RLock()
_live = {}          # number -> Popen, for the jobs this process started
_loaded = None


# ── The list of jobs, kept on disk so that yesterday's can still be brought in ──

def _jobs() -> dict:
    global _loaded
    with _lock:
        if _loaded is None:
            try:
                _loaded = {int(k): v for k, v in json.loads((JOBS_DIR / "jobs.json").read_text(encoding="utf-8")).items()}
            except (OSError, ValueError):
                _loaded = {}
            for job in _loaded.values():
                if job["state"] == "running":
                    job["state"] = "stopped"        # he was closed while it ran
        return _loaded


def _save():
    with _lock:
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        part = JOBS_DIR / "jobs.json.part"
        part.write_text(json.dumps(_jobs(), indent=1), encoding="utf-8")
        os.replace(part, JOBS_DIR / "jobs.json")


def _pick(number, *states):
    """The job with that number, else the latest one in one of these states."""
    jobs = _jobs()
    if number:
        return jobs.get(int(number))
    return next((jobs[n] for n in sorted(jobs, reverse=True) if not states or jobs[n]["state"] in states), None)


def latest_for(folder=None):
    """The newest job in that project; without one, the newest of all."""
    return next((j for n, j in sorted(_jobs().items(), reverse=True) if folder is None or Path(j["project"]) == Path(folder)), None)


def _fresh():
    """The job he and the user would both mean by "it": running, waiting, or closed within the hour."""
    job = _pick(0)
    if job and (job["state"] in ("running", "done", "failed", "stopped") or time.time() - (job.get("ended") or 0) < 3600):
        return job
    return None


def running() -> list:
    return [j for j in _jobs().values() if j["state"] == "running"]


# ── git and Claude Code ──

def brief():
    """The job the notch mentions: one that is running, or one that ended within the hour and is waiting to be looked at. No code in it."""
    job = next(iter(running()), None) or _fresh()
    if job is None or job["state"] not in ("running", "done", "failed"):
        return None
    if job["state"] != "running" and time.time() - (job.get("ended") or 0) > 3600:
        return None
    return {"name": job["name"], "state": job["state"], "started": job.get("started"), "ended": job.get("ended")}


def _git(folder, *args, timeout=60):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"})


def _claude():
    """The program itself, not the .cmd beside it: a .cmd would read the arguments a second time."""
    shim = (shutil.which("claude.exe") or shutil.which("claude")
            or shutil.which("claude", path=os.pathsep.join((os.path.expandvars(r"%APPDATA%\npm"), str(Path.home() / ".local" / "bin")))))
    if not shim:
        return None
    if shim.lower().endswith(".exe"):
        return shim
    exe = Path(shim).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    return str(exe) if exe.is_file() else None


def _env() -> dict:
    # Without a key or address meant for something else, it uses the user's own sign-in
    env = {k: v for k, v in terminal_tools._child_env().items() if not re.match(r"CLAUDE|ANTHROPIC|GIT_|GH_|GITHUB_", k, re.IGNORECASE)}
    # The list of forbidden commands above goes by how they are written, and "git -C . push" got past it. So git
    # itself can't push from here: every push address leads nowhere, a hook refuses, and there is no sign-in to use.
    nowhere = JOBS_DIR / "no-push"
    nowhere.mkdir(parents=True, exist_ok=True)
    (nowhere / "pre-push").write_text("#!/bin/sh\necho 'Pushing is not allowed from a coding job.' >&2\nexit 1\n", encoding="utf-8", newline="\n")
    settings = [("core.hooksPath", nowhere.as_posix()), ("url.no-push-from-a-coding-job://.pushInsteadOf", ""), ("credential.helper", "")]
    env["GIT_CONFIG_COUNT"] = str(len(settings))
    for i, (key, value) in enumerate(settings):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GH_CONFIG_DIR=str(nowhere))
    return env


def _command(job: dict) -> list:
    command = [_claude(), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "auto", "--permission-prompts", "none",
               "--strict-mcp-config", "--setting-sources", "project", "--tools", TOOLS, "--disallowed-tools", ",".join(NEVER),
               "--append-system-prompt", _BRIEF.format(project=job["project"])]
    if os.getenv("ALFRED_CLAUDE_MODEL"):
        command += ["--model", os.environ["ALFRED_CLAUDE_MODEL"]]
    if job.get("session"):
        command += ["--resume", job["session"]]
    return command


def _launch(job: dict, message: str):
    command = _command(job)
    job.update(state="running", started=time.time(), ended=None, said="", log=str(JOBS_DIR / f"job_{job['number']}.log"))
    with open(job["log"], "wb") as sink:
        process = subprocess.Popen(command, cwd=job["copy"], env=_env(), stdin=subprocess.PIPE, stdout=sink, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    # The request goes in as text, never as part of a command line
    process.stdin.write(message.encode("utf-8"))
    process.stdin.close()
    with _lock:
        _live[job["number"]] = process
        _save()
    _tell_screen("started")
    threading.Thread(target=_watch, args=(job, process), daemon=True, name=f"coding-job-{job['number']}").start()


def _events(job: dict):
    try:
        with open(job["log"], encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield event
    except OSError:
        return


def _spoken(text: str) -> str:
    """The first paragraph, as something to say."""
    import plain_speech
    first = re.split(r"\n\s*\n", plain_speech.without_code(text or ""))[0]
    first = re.sub(r"[*_`#>]+", "", re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", first))
    first = re.sub(r"\s+", " ", first).strip()
    if len(first) > 320:
        first = first[:320].rsplit(". ", 1)[0].rstrip(".") + "."
    return first


def _watch(job: dict, process):
    try:
        process.wait(timeout=LIMIT_SECONDS)
    except subprocess.TimeoutExpired:
        job["state"] = "stopped"
        job["said"] = f"It was still going after {LIMIT_SECONDS / 60:.0f} minutes, so I stopped it."
        terminal_tools._kill_tree(process.pid)
        process.wait()
    last = {}
    for event in _events(job):
        job["session"] = event.get("session_id") or job.get("session")
        if event.get("type") == "result":
            last = event
    files = _changed(job)
    with _lock:
        asked_to_stop = job["state"] == "stopped" and not job["said"]
        job["ended"] = time.time()
        if job["state"] == "running":
            ok = process.returncode == 0 and last and not last.get("is_error")
            job["state"] = "done" if ok else "failed"
            job["said"] = _spoken(str(last.get("result") or "")) or ("It finished without saying what it did." if ok else "It ended without giving a reason.")
        job["files"] = files
        _save()
        _live.pop(job["number"], None)
    _tell_screen("changed")
    more = job.pop("next", None)
    if more and job["state"] == "done" and Path(job["copy"]).is_dir():
        _launch(job, more)
        terminal_tools._announce(f"The first part is done in {job['name']}. Claude Code is on to the next.")
        return
    opens = job.pop("open_after", False) and job["state"] == "done"
    if not asked_to_stop:
        news = _news(job)
        terminal_tools._announce(re.sub(r"Say, show me, to see it, or, bring it in,", "I'm opening it for you now. Say, bring it in,", news) if opens else news)
    if opens:
        from tools import show_project
        print(f"[Coding] Opening {job['name']}, as asked: {show_project.show_project(job['name'], True)}")


def show_when_done() -> str:
    """Open the project in the browser by itself as soon as the coding job that is running now has finished. For "once it's done, open it"."""
    job = _pick(0, "running")
    if job is None:
        return "Error: no coding job is running now. Use show_project."
    with _lock:
        job["open_after"] = True
        _save()
    return f"I'll open {job['name']} for you the moment it's done."


def _changed(job: dict) -> int:
    """How many files differ from where it began, committed or not."""
    try:
        _git(job["copy"], "add", "-A", "-N")
        return len([x for x in _git(job["copy"], "diff", "--name-only", job["base"]).stdout.splitlines() if x.strip()])
    except (OSError, subprocess.SubprocessError):
        return 0


def _files(n: int) -> str:
    return "1 file" if n == 1 else f"{n} files"


def _news(job: dict) -> str:
    name = job["name"]
    if job["state"] == "done":
        after = (f" It changed {_files(job['files'])}, in a separate copy. Say, show me, to see it, or, bring it in, when you want that in the project." if job["files"]
                 else " It didn't change any files.")
        return f"Claude Code has finished in {name}. {job['said']}{after}"
    return f"Claude Code didn't finish in {name}. {job['said']}"


# ── What he can do with them ──

def start_coding_job(project: str, task: str) -> str:
    """Hand real coding work to Claude Code: fix a bug, build or change a feature, refactor, write tests, or investigate code. It works in the background in a separate copy of the project; the user is told when it is done.

    project: the project's name
    task: the whole request in the user's own words, with every detail they gave
    """
    folder = folders.resolve(project) or named_in(project)
    if folder is None or not str(task or "").strip():
        return f"Error: I can't find a project called '{project}'.{folders.suggest(project)}" if folder is None else "Error: what should it do?"
    if not _claude():
        return "Error: Claude Code isn't installed on this PC, or I can't find it."
    if len(running()) >= MAX_RUNNING:
        return f"Error: Claude Code already has {len(running())} jobs running. One of them has to finish first."
    top = _git(folder, "rev-parse", "--show-toplevel")
    base = _git(folder, "rev-parse", "HEAD")
    if top.returncode or base.returncode or Path(top.stdout.strip()).resolve() != Path(folder).resolve():
        return f"Error: {folder.name} has no git history of its own, so I can't give Claude Code a safe copy of it."
    unsaved = bool(_git(folder, "status", "--porcelain", "--untracked-files=no").stdout.strip())
    with _lock:
        number = max(_jobs(), default=0) + 1
        slug = "-".join(re.findall(r"[a-z0-9]+", task.lower())[:5])[:40].strip("-") or "job"
        branch = f"alfred/{number}-{slug}"
        copy = JOBS_DIR / f"{re.sub(r'[^A-Za-z0-9]+', '-', folder.name)[:24]}-{number}"
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        made = _git(folder, "worktree", "add", "-b", branch, str(copy), "HEAD", timeout=180)
        if made.returncode:
            return f"Error: I couldn't make a separate copy of {folder.name}: {made.stderr.strip()[-200:]}"
        job = {"number": number, "name": folder.name, "project": str(folder), "task": task.strip()[:4000], "branch": branch, "copy": str(copy),
               "base": base.stdout.strip(), "files": 0, "session": None}
        _jobs()[number] = job
        try:
            _launch(job, job["task"])
        except OSError as e:
            del _jobs()[number]
            _remove_copy(job)
            return f"Error: Claude Code wouldn't start: {e}"
    print(f"[Coding] Job {number} in {folder}: {task[:120]}")
    return (f"Claude Code is working on it in {folder.name}. I'll tell you when it's done."
            + (" It started from your last commit, so changes you haven't committed aren't in its copy." if unsaved else ""))


def continue_coding_job(message: str, job: int = 0) -> str:
    """Tell Claude Code something more about a coding job that has ended: a correction, an addition, or to carry on after it was stopped.

    message: what to tell it, in the user's own words
    job: job number, 0 for the latest
    """
    target = _pick(job, "running", "done", "failed", "stopped")
    if target is None or not Path(target["copy"]).is_dir():
        return "Error: there is no finished coding job to go on with."
    if target["state"] == "running":
        with _lock:
            target["next"] = f"{target['next']}\n\n{message}" if target.get("next") else message
            _save()
        return f"It's still busy with the last part. I'll pass that on the moment it's done."
    if target["state"] not in ("done", "failed", "stopped"):
        return "Error: that job has been closed. Start a new one."
    if len(running()) >= MAX_RUNNING:
        return "Error: Claude Code already has two jobs running."
    _launch(target, message if target.get("session") else f"{target['task']}\n\n{message}")
    return f"I've told Claude Code. It's back at work in {target['name']}."


def coding_jobs(action: str = "check", job: int = 0) -> str:
    """See how Claude Code is getting on with a coding job, stop it, or open its copy of the project in VS Code.

    action: check, stop or open
    job: job number, 0 for the latest
    """
    target = _pick(job, "running") or _pick(job)
    if target is None:
        return "Claude Code hasn't been given any work yet."
    act = str(action).lower()
    if act.startswith("stop"):
        process = _live.get(target["number"])
        if target["state"] != "running" or process is None:
            return "Nothing is running."
        with _lock:
            target["state"], target["said"] = "stopped", ""
        terminal_tools._kill_tree(process.pid)
        end = time.time() + 8
        while _live.get(target["number"]) is process and time.time() < end:
            time.sleep(0.05)        # until its watcher has written down where it got to, so it can be continued
        return f"I've stopped Claude Code in {target['name']}. What it had done is kept."
    if act.startswith("open"):
        if not Path(target["copy"]).is_dir():
            return "Error: that copy is gone."
        code = shutil.which("code")
        if not code:
            return "Error: I can't find VS Code."
        subprocess.Popen([code, target["copy"]], creationflags=subprocess.CREATE_NO_WINDOW)
        return f"Its copy of {target['name']} is opening in VS Code."
    if target["state"] == "running":
        minutes = (time.time() - target["started"]) / 60
        took = "less than a minute" if minutes < 1 else "a minute" if minutes < 1.5 else f"{minutes:.0f} minutes"
        doing = ""
        for event in _events(target):
            if event.get("type") == "assistant":
                for part in (event.get("message") or {}).get("content") or []:
                    if isinstance(part, dict) and part.get("type") == "text" and part.get("text", "").strip():
                        doing = _spoken(part["text"])
        return f"Claude Code has been at it for {took} in {target['name']}." + (f" The last thing it said: {doing}" if doing else "")
    if target["state"] in ("done", "failed"):
        return _news(target)
    if target["state"] == "stopped":
        return f"The job in {target['name']} was stopped before it finished. {target['said']}".strip()
    return f"The last job, in {target['name']}, is {'in the project now' if target['state'] == 'brought in' else 'thrown away'}. {target['said']}"


def finish_coding_job(keep: bool = True, job: int = 0) -> str:
    """Bring a finished coding job's changes into the user's project, or throw them away. Only when the user says so.

    keep: true to bring them in, false to throw them away
    job: job number, 0 for the latest
    """
    keep = str(keep).lower() not in ("false", "0", "no")
    target = _pick(job, "done") or _pick(job, "failed", "stopped")
    if target is None or target["state"] in ("brought in", "thrown away"):
        return "Error: there are no changes waiting."
    if target["state"] == "running":
        return "Error: it is still working."
    project, name = target["project"], target["name"]
    if not keep:
        _remove_copy(target)
        target["state"] = "thrown away"
        _save()
        _tell_screen("changed")
        return f"Thrown away. {name} is as it was."
    if _git(project, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        return f"Error: {name} is in the middle of another merge. That has to be finished first."
    loose = [x for x in _git(target["copy"], "status", "--porcelain", "--untracked-files=all").stdout.splitlines() if x.strip()]
    if len(loose) > 100:
        return f"Error: Claude Code left {len(loose)} files uncommitted, which looks like more than code. Have a look at its copy first."
    if loose:
        _git(target["copy"], "add", "-A")
        saved = _git(target["copy"], "commit", "-m", f"Remaining changes: {target['task'][:60]}")
        if saved.returncode:
            return f"Error: I couldn't save its last changes: {(saved.stderr or saved.stdout).strip()[-200:]}"
    if _git(project, "rev-list", "--count", f"{target['base']}..{target['branch']}").stdout.strip() in ("", "0"):
        return "Error: it made no changes, so there is nothing to bring in."
    merged = _git(project, "merge", "--no-edit", target["branch"], timeout=180)
    if merged.returncode:
        if _git(project, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
            _git(project, "merge", "--abort")
            return f"Error: its changes clash with newer ones in {name}. I've left the project as it was, and its copy is still there."
        return f"Error: git wouldn't bring them in, most likely because you have uncommitted changes in the same files. Nothing was changed. {merged.stderr.strip()[-160:]}"
    where = _git(project, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    target["tip"] = _git(project, "rev-parse", target["branch"]).stdout.strip()
    _remove_copy(target)
    target["state"] = "brought in"
    _save()
    _tell_screen("changed")
    return f"Done. {_files(target['files'])} changed in {name}, on {where}. Nothing has been pushed."


def project_name(project) -> str:
    folder = folders.resolve(str(project or "")) or named_in(str(project or ""))
    return folder.name if folder else str(project)


def where_in_words(job=0) -> str:
    target = _pick(job, "running", "done", "failed", "stopped")
    return f" in {target['name']}" if target else ""


def finish_in_words(keep, job=0) -> str:
    target = _pick(job, "done") or _pick(job, "failed", "stopped")
    if target is None:
        return "finish the coding job"
    what = f"Claude Code's changes to {_files(target.get('files', 0))}"
    return f"throw away {what} for {target['name']}, for good" if str(keep).lower() in ("false", "0", "no") else f"bring {what} into {target['name']}"


def _remove_copy(job: dict):
    """The copy and its branch. git deletes a branch only by name, and these names are all alfred/..."""
    _git(job["project"], "worktree", "remove", "--force", job["copy"], timeout=120)
    _git(job["project"], "worktree", "prune")
    if job["branch"].startswith("alfred/"):
        _git(job["project"], "branch", "-D", job["branch"])


def stop_all():
    """He is being closed."""
    for job in running():
        coding_jobs("stop", job["number"])


# ── What the Work page shows ──

def _tell_screen(what: str):
    try:
        import shared
        shared.event_queue.put({"type": "coding", "value": what})
    except Exception as e:
        print(f"[Coding] Couldn't tell the screen: {e}")


_KINDS = [      # what a command is for, as far as it shows
    (r"git (?:-C \S+ )?(?:commit|add)\b", "Saving its work"),
    (r"\b(?:npm|pnpm|yarn) (?:i|ci|install|add)\b|\bpip install\b", "Installing packages"),
    (r"\b(?:pytest|vitest|jest|playwright|unittest|(?:npm|pnpm|yarn) (?:run )?test|manage\.py test|flutter test)\b|\bnode --test\b", "Testing it"),
    (r"\b(?:npm|pnpm|yarn) run (?:build|lint|check|typecheck)\b|\btsc\b|\bflutter (?:build|analyze)\b", "Checking that it builds"),
    (r"\bcat\s*>|\bsed -i|\btee\b|writeFile|write_text|\bSet-Content\b", "Changing files"),
    (r"^\s*(?:cd [^&;]+(?:&&|;)\s*)?(?:cat|sed -n|ls|head|tail|grep|rg|find|wc|tree|git (?:ls-files|log|diff|status|show|grep)|Get-Content|Get-ChildItem)\b", "Reading the code"),
]
_reading = {}       # number -> how far its log has been read, and the steps so far


def _step(part: dict) -> dict:
    tool, given = part.get("name"), part.get("input") or {}
    path = str(given.get("file_path") or given.get("notebook_path") or "")
    name = re.split(r"[\\/]", path)[-1]
    if tool == "Read":
        return {"kind": "look", "text": f"Reading {name}"}
    if tool in ("Edit", "Write", "NotebookEdit"):
        return {"kind": "change", "text": f"{'Writing' if tool == 'Write' else 'Changing'} {name}"}
    if tool in ("Grep", "Glob"):
        return {"kind": "look", "text": f"Looking for {str(given.get('pattern', ''))[:80]}"}
    if tool == "WebSearch":
        return {"kind": "look", "text": f"Searching the web for {str(given.get('query', ''))[:80]}"}
    if tool in ("Bash", "PowerShell"):
        command = str(given.get("command", ""))
        what = given.get("description") or next((words for pattern, words in _KINDS if re.search(pattern, command)), "Trying something out")
        return {"kind": "run", "text": str(what)[:140], "detail": command[:1500]}
    return {"kind": "run", "text": str(given.get("description") or {"Task": "Working on a part of it", "Skill": "Looking up how to do it"}.get(tool, "Working on it"))[:140]}


def _steps(job: dict) -> list:
    """What it has done so far. The log grows to hundreds of kilobytes, so only the new end of it is read."""
    with _lock:
        seen = _reading.get(job["number"])
        if seen is None or seen["started"] != job.get("started"):
            seen = _reading[job["number"]] = {"started": job.get("started"), "at": 0, "steps": []}
        try:
            with open(job["log"], "rb") as f:
                f.seek(seen["at"])
                new = f.read()
        except (OSError, KeyError):
            return seen["steps"]
        whole = new[:new.rfind(b"\n") + 1]
        seen["at"] += len(whole)
        for line in whole.decode("utf-8", "replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "assistant" or event.get("parent_tool_use_id"):
                continue
            for part in (event.get("message") or {}).get("content") or []:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    step = _step(part)
                    if not (seen["steps"] and seen["steps"][-1] == step):
                        seen["steps"].append(step)
                elif isinstance(part, dict) and part.get("type") == "text" and part.get("text", "").strip():
                    import plain_speech
                    words = re.sub(r"[*`]+", "", plain_speech.without_code(part["text"]))[:1200]
                    if words:
                        seen["steps"].append({"kind": "say", "text": words})
        return list(seen["steps"])


def _diff(job: dict) -> list:
    """The files that differ from where it began, with the lines that changed."""
    copy = Path(job["copy"])
    # Read-only and without git's lock: taking that could make a commit of Claude Code's own fail
    look = ["-c", "core.quotepath=off", "--no-optional-locks", "diff", "--no-color", "--no-ext-diff", "-U2"]
    if copy.is_dir():
        text = _git(copy, *look, job["base"]).stdout
        extra = [x for x in _git(copy, "-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard").stdout.splitlines() if x][:40]
    elif job.get("tip"):
        text, extra = _git(job["project"], *look, job["base"], job["tip"]).stdout, []
    else:
        return []
    files = []
    for block in re.split(r"(?m)^diff --git ", text)[1:]:
        head, *rest = block.splitlines()
        name = head.rsplit(" b/", 1)[-1].strip('"')
        begin = next((i for i, x in enumerate(rest) if x.startswith("@@")), None)
        lines = rest[begin:] if begin is not None else []
        files.append({"name": name, "new": any(x.startswith("new file") for x in rest[:3]), "gone": any(x.startswith("deleted file") for x in rest[:3]),
                      "added": sum(x.startswith("+") for x in lines), "removed": sum(x.startswith("-") for x in lines),
                      "lines": [x[:300] for x in lines[:400]], "more": max(0, len(lines) - 400)})
    for name in extra:
        try:
            raw = (copy / name).read_bytes() if (copy / name).stat().st_size < 400_000 else b"\0"
        except OSError:
            continue
        lines = [] if b"\0" in raw else ["+" + x[:300] for x in raw.decode("utf-8", "replace").splitlines()]
        files.append({"name": name, "new": True, "gone": False, "added": len(lines), "removed": 0, "lines": lines[:400], "more": max(0, len(lines) - 400)})
    return files[:60]


def view(number: int = 0) -> dict:
    """Everything the Work page draws."""
    with _lock:
        jobs = [dict(j) for _, j in sorted(_jobs().items(), reverse=True)][:20]
    job = next((j for j in jobs if j["number"] == number), jobs[0] if jobs else None)
    short = [{k: j.get(k) for k in ("number", "name", "task", "state", "started", "ended", "said")} for j in jobs]
    if job is None:
        return {"jobs": [], "job": None}
    try:
        files = _diff(job)
    except (OSError, subprocess.SubprocessError):
        files = []
    return {"jobs": short, "job": {**next(j for j in short if j["number"] == job["number"]), "steps": _steps(job)[-200:], "files": files,
                                   "copy": Path(job["copy"]).is_dir()}, "now": time.time()}


def show_work() -> str:
    """Show the user what Claude Code is doing: every step and the lines it changes, live, on the Work page of the app. For "show me where you're working"."""
    if not _jobs():
        return "Claude Code hasn't been given any work yet."
    _tell_screen("show")
    try:
        from tools import pc_tools
        pc_tools.bring_him_forward()
    except Exception as e:
        print(f"[Coding] Couldn't bring the app forward: {e}")
    return "It's on the screen."


# ── Understanding "fix the login bug in Intezam" without asking a model ──

_CLAUDE = r"(?:claude|clod|cloud|claud)(?:[ -]?code)?"
_RE_LEAD = re.compile(rf"^(?:(?:hey|ok|okay|please|alfred|jarvis|friday|can you|could you|will you|would you|i (?:want|need) you to|just|now|"
                      rf"so|and|also|then|yes|yeah|no|actually|bro|but|i (?:said|meant)|i (?:told|asked) you(?: to)?|(?:in|on|for) (?:the |my )?[\w' -]{{2,40}}? (?:project|app|repo|website|site)|"
                      rf"(?:ask|tell|get|have|let|use) {_CLAUDE}(?: to)?|{_CLAUDE},?)[\s,]+)+", re.IGNORECASE)
_RE_SURE = re.compile(r"^(?:fix|debug|implement|refactor|build|redesign|write (?:some |the |more )?tests?|figure out why|find out why)\b", re.IGNORECASE)
_RE_LIKELY = re.compile(r"^(?:add|make|create|change|update|improve|optimi[sz]e|remove|finish|write|rewrite|replace|clean up)\b", re.IGNORECASE)
_RE_NOT_CODE = re.compile(r"\b(?:remind\w*|calendar|meeting|appointment|tasks?|to-?do|notes?|folders?|director(?:y|ies)|files?|shortcut|playlist|commit|branch|email to|message to)\b", re.IGNORECASE)
_NOT_NAMES = {"bug", "hop", "wild", "extern", "beacon", "muslim", "new folder"}      # words first, projects second


def _sound(text: str) -> str:
    """Roughly how it sounds: "Tick-Tack-Tock" and "Tic-Tac-Toe" come out almost the same."""
    text = folders._squash(text).replace("ck", "k").replace("c", "k").replace("ph", "f")
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[eh]$", "", text))


_RE_ASKED = re.compile(
    r"\b(?:how(?:'s| is| are) (?P<a>.+?) (?:going|doing|coming(?: along)?|getting on|looking|progressing)\b|"
    r"(?:status|state|progress|update|updates|news) (?:of|on|in|with|about|for|from) (?P<b>.+)|"
    r"what(?:'s| is| has been|'s been) (?:going on|happening|new|left|the latest)(?: to do)? (?:in|with|on|at|for) (?P<c>.+)|"
    r"(?:tell me|talk to me|remind me) (?:more )?about (?P<d>.+)|what(?:'s| is) (?P<e>.+?) (?:about|for)$|"
    r"what (?:should|do|must|can) i (?:need to )?do (?:next )?(?:in|on|with|for) (?P<f>.+)|what did i (?:last )?(?:do|change) (?:in|on|with) (?P<g>.+)|"
    r"(?:open|show me|run|start|launch|stop|test|fix|update) (?P<h>[\w' -]+?) (?:project|repo)\b|(?:the |my )(?P<i>[\w' -]+?) (?:project|repo)\b|(?:\b(?:is|in|on|for|of|about|with) )(?P<j>[\w'-]+(?: [\w'-]+){0,2}?) (?:project|repo)\b)", re.IGNORECASE)


def _own_first_name() -> str:
    return folders._squash((os.getenv("ALFRED_USER_NAME") or "").split(" ")[0])


def _asked_about(text: str):
    """The project in a question that has a place for one: "how is Hop going". There even "Hop", "Wild" or "Leadline" can only be
    a project, while "how is the bug going" is about a bug."""
    low = re.sub(r"[?.!]+$", "", (text or "").strip())
    match = _RE_ASKED.search(low)
    slot = next((g for g in match.groups() if g), "") if match else ""
    marked = bool(re.search(r"\b(?:project|repo|repository|app|website|site)$", slot, re.IGNORECASE)) or bool(match and (match["h"] or match["i"] or match["j"]))
    slot = re.sub(r"\s+(?:now|today|so far|lately|these days|please|right now)$", "", slot, flags=re.IGNORECASE)
    article = re.match(r"(?:the|a|an|this|that|your|his|her)\s", slot, re.IGNORECASE)
    slot = re.sub(r"^(?:the|my|our)\s+", "", slot, flags=re.IGNORECASE)
    if not slot or len(slot.split()) > 5 or article and not marked:
        return None
    squash, found = folders._squash, []
    bare = squash(re.sub(r"\s+(?:project|repo|repository|app|website|site)$", "", slot, flags=re.IGNORECASE))
    whole, sound = squash(slot), _sound(bare)
    if len(bare) < 3 or bare == _own_first_name():
        return None
    for name, path in folders.projects().items():
        if path == folders.JARVIS_ROOT and not marked:
            continue            # "how is Jarvis doing" is asked of him, not of his code
        for key in filter(None, (squash(name), squash(folders.title(path)))):
            if key == whole:
                found.append((1.0, path))
            elif key == bare:
                found.append((0.99, path))
            elif len(bare) >= 5 and key.startswith(bare):
                found.append((0.95, path))
            elif bare[0] == key[0] and abs(len(bare) - len(key)) <= 2 and len(bare) >= 4:
                likeness = max(difflib.SequenceMatcher(None, sound, _sound(key)).ratio(), difflib.SequenceMatcher(None, bare, key).ratio())
                if likeness >= 0.75:
                    found.append((likeness * 0.94, path))
    if not found:
        return None
    best = max(f[0] for f in found)
    return max((f for f in found if f[0] >= best - 0.005), key=lambda f: (squash(f[1].name) in (whole, bare), folders.last_worked_on(f[1])))[1]


def called(folder) -> str:
    """What to call it aloud: nobody says "New folder (4)"."""
    title = folders.title(folder)
    return title if title and re.match(r"new folder", Path(folder).name, re.IGNORECASE) else Path(folder).name


def named_in(text: str):
    """The project named in a sentence, also when it was heard a little wrong ("Intezam"). None if none is."""
    squash = folders._squash
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    said = {squash("".join(words[i:i + n])) for n in (1, 2, 3) for i in range(len(words) - n + 1)}
    asked = _asked_about(text)
    if asked:
        return asked
    best, score, close = None, 0.0, []
    for name, path in folders.projects().items():
        title = squash(folders.title(path))
        if len(title) >= 5 and title != squash(name) and any(s == title or len(s) >= 9 and s in title for s in said):
            close.append((0.97, path))
        key = squash(name)
        if len(key) < 3:
            continue
        if name in _NOT_NAMES or len(key) < 5:
            found = 1.0 if re.search(rf"\b{re.escape(name)} (?:project|app|repo)\b|\b(?:in|on|for|to) (?:my |the )?{re.escape(name)}[\s.!?]*$", text, re.IGNORECASE) else 0.0
        else:
            found = max((difflib.SequenceMatcher(None, key, s).ratio() for s in said if abs(len(s) - len(key)) <= 2 and s[:1] == key[:1]), default=0.0)
            if found < 1 and any(len(s) >= 7 and s in key for s in said):
                found = 0.96        # "my portfolio" is mihir-portfolio, sooner than a folder spelt almost like it
        close.append((found, path))
        if found > score:
            best, score = path, found
    score = max((c[0] for c in close), default=0)
    if score >= 0.8:
        if score == 1:
            return max((c for c in close if c[0] == 1), key=lambda c: len(squash(c[1].name)))[1]      # "Aarohana app", not "aarohana"
        # "My portfolio" fits two folders: the one they work on is the one they mean
        return max((c for c in close if c[0] >= max(0.8, score - 0.035)), key=lambda c: (folders.last_worked_on(c[1]), c[0]))[1]
    # The project being worked on is the likeliest one to be meant: "TikTok", right after a job in Tic-Tac-Toe
    job = _fresh()
    if job and len(folders._squash(job["name"])) >= 5:
        key = _sound(job["name"])
        if any(s[:1] == folders._squash(job["name"])[:1] and len(s) >= 5 and difflib.SequenceMatcher(None, key, _sound(s)).ratio() >= 0.7 for s in said):
            return Path(job["project"])
    return None


_SEE = (r"(?:show|run|start|launch|preview|demo|try|play|display|see|let me (?:see|try|play)|let'?s (?:see|try|play)|i (?:want|need|would like|wanna) (?:to )?(?:see|try|play)|"
        r"how (?:do|can|should|would) i (?:start|run|open|play|see|use|try)|how to (?:start|run|open|play|see|use|try)|where (?:can|do) i (?:see|play|try))")
_RE_SEE = re.compile(rf"^{_SEE}\b|\b(?:dikhao|dikha do|chalao|chala do)$", re.IGNORECASE)
_RE_IT = re.compile(r"^(?:(?:me|us|mujhe)\b ?)?(?:it|that|this|(?:how )?(?:it|that) looks?(?: like)?|what it looks like)?(?: (?:to me|now|please|again|running|working|first))*$", re.IGNORECASE)
_RE_THE_PROJECT = re.compile(r"^(?:me |us |mujhe )?(?:the |my |that |this )?(?:project|app|game|site|website|page|preview|demo|result|output|(?:final )?(?:version|product)|"
                             r"what (?:you|he|it|claude|cloud)(?:'ve|'s| has| have)? (?:made|built|did|done|changed|added))(?: (?:that |which )?(?:you|he|we|i|claude|cloud)(?:'re|'s|'m| are| is| am| were| was)? (?:working on|doing|making|building|worked on|made|built|changed))?(?: (?:to me|now|please|again|running|working|first))*$", re.IGNORECASE)
_RE_THE_WORK = re.compile(rf"\b(?:where|what|how) (?:you|he|it|{_CLAUDE})(?:'?s|'?re| is| are)? (?:working|doing|coding|writing|changing)\b|\b(?:show|see|open|watch)\b.{{0,14}}\b(?:the|his|its|your|{_CLAUDE}'?s?) (?:(?:live )?work|progress|steps|changes|code|coding|diff)\b"
                          rf"|\bwatch (?:you|him|it|{_CLAUDE})(?: work\w*)?$|\b(?:show|open) (?:me )?(?:the )?work page\b", re.IGNORECASE)
_FILLER = set("me my us the a an project app game site website page it to in on up of please again now browser first and so i can you your for its how looks look like with new running mujhe zara wala alfred jarvis friday".split())


def _wants_to_see(task: str, project):
    """What to call when it asks to see a project or the work on it, else None."""
    job = _fresh()
    task = re.sub(r"[,\s]+(?:before|and then|once|so (?:that )?i)\b.*$", "", task.strip(" .!?"), flags=re.IGNORECASE)
    if (job or re.search(rf"\bwhere (?:you|he|{_CLAUDE})\b.*\bworking\b", task, re.IGNORECASE) and _pick(0)) and _RE_THE_WORK.search(task):
        return "show_coding_work", {}
    lead = _RE_SEE.search(task)
    if lead is None:
        # A clipped start: "Tic-Tac-Toe score counter, before you bring it in"
        return None
    rest = (task[:lead.start()] + task[lead.end():]).strip(" .,")
    if project is not None:
        if Path(project) == folders.JARVIS_ROOT:
            return None
        about = _FILLER | set(re.findall(r"[a-z]+", job["task"].lower() if job and Path(job["project"]) == Path(project) else ""))
        name = folders._squash(project.name)
        left = [w for w in re.findall(r"[a-z]{2,}", rest.lower()) if w not in about and w not in name and _sound(w) not in _sound(project.name)
                and difflib.SequenceMatcher(None, _sound(w), _sound(project.name)).ratio() < 0.7]
        return ("show_project", {"project": project.name}) if not left else None
    if job is None:
        return None
    just_now = job["state"] == "running" or time.time() - (job.get("ended") or 0) < 1200
    if _RE_THE_PROJECT.match(rest) or (just_now and _RE_IT.match(rest) and not re.match(r"^(?:play|try|start|see|display)(?: (?:it|that|this))? ?(?:again|now|please)?$", task, re.IGNORECASE)):
        return "show_project", {"project": job["name"]}
    return None


def _at_hand():
    """The project in front of them: the one that is open, or that was worked on in the last twenty minutes."""
    from tools import show_project
    showing = show_project.now_showing()
    if showing:
        folder = folders.projects().get(showing["name"].lower())
        if folder:
            return folder
    job = _fresh()
    if job and (job["state"] == "running" or time.time() - (job.get("ended") or 0) < 1200):
        return Path(job["project"])
    return None


def give(project, task: str):
    """New work goes to the job that is still open in that project, if there is one: started afresh, it wouldn't have those changes."""
    job = latest_for(project)
    if job and job["state"] in ("running", "done", "stopped", "failed") and Path(job["copy"]).is_dir():
        return "continue_coding_job", {"message": task, "job": job["number"]}
    return "start_coding_job", {"project": project.name, "task": task}


_RE_OTHER_THINGS = re.compile(r"\b(?:list|event|song|music|track|volume|brightness|timer|alarm|joke|story|poem|voice|persona|password|coffee|tea|food|order|shopping|contact|photo|"
                              r"wallpaper|routine|room|bed|call|e?mail|message|report|summary|sense|sure|wi-?fi|bluetooth|sentence|your|yourself|louder|quieter|slower)\b|^\w+ me\b", re.IGNORECASE)
_RE_HOW_IS_IT = re.compile(r"\b(?:what(?:'s| is| has| was|'ve i)?.{0,14}\b(?:going on|happening|new|left|the status|the state|the latest|been done|changed)|how(?:'s| is| are)\b.{0,40}\b(?:going|doing|coming along|getting on|looking)|"
                           r"(?:status|state|progress) (?:of|on|in|with)|(?:any|give me an?|what's the) (?:update|news)s? (?:on|about|from|for|in)|what did i (?:last )?(?:do|change|work on)|where (?:did|was) i)\b", re.IGNORECASE)


_RE_WHAT_IS_IT = re.compile(r"\b(?:tell me|talk to me|remind me) (?:more )?about\b|\bwhat(?:'s| is| was) (?:my |the )?[\w' ().-]{2,40}? (?:about|for|project)$|\b(?:describe|explain) (?:my |the )?[\w' -]+$", re.IGNORECASE)
_RE_WHEN_DONE = re.compile(r"\b(?:once|when|after|as soon as|the moment)\b.{0,24}\b(?:done|finish\w*|ready|complete\w*|over)\b", re.IGNORECASE)
_RE_OPEN_IT = re.compile(r"\b(?:open|show|run|launch|start)\b (?:me |us )?(?:it|that|the (?:game|project|app|site|website|page|result)|what)\b", re.IGNORECASE)
_RE_MY_PROJECTS = re.compile(r"\b(?:how (?:are|is)|status of|update on|list|tell me about|what are|which are|show me|name) (?:all )?(?:of )?my (?:\w+ )?projects\b|\b(?:what|which|how many) projects?\b.{0,14}\b(?:do i have|have i|i have|am i|was i|did i|i(?:'m| am) working)\b", re.IGNORECASE)


def _same_work(one: str, other: str) -> bool:
    return difflib.SequenceMatcher(None, one.lower().strip(" .!?"), other.lower().strip(" .!?")).ratio() > 0.9


def _ago(seconds: float) -> str:
    days = int((time.time() - seconds) // 86400)
    return "today" if days < 1 else "yesterday" if days < 2 else f"{days} days ago" if days < 14 else f"{days // 7} weeks ago" if days < 60 else f"{days // 30} months ago"


def _purpose(folder) -> str:
    """The first sentence or two of its README that say what it is."""
    folder, text = Path(folder), ""
    try:
        text = (folder / "README.md").read_text(encoding="utf-8", errors="ignore")[:6000]
    except OSError:
        # No README: a specification or a context file usually says "Intazaam is a ..."
        says = re.compile(rf"(?:^|[.\n] *)[*_]*({re.escape(folder.name)}[*_]* (?:is|helps|lets|gives|brings) [^\n]{{20,400}}?[.])(?:\s|$)", re.IGNORECASE)
        for doc in [d for where in ("*.md", "*[Dd]ocs*/*.md") for d in sorted(folder.glob(where))][:20]:
            try:
                found = says.search(doc.read_text(encoding="utf-8", errors="ignore")[:200000])
            except OSError:
                continue
            if found:
                said = re.sub(r"[*_`]+", "", found.group(1))
                return said if len(said) <= 260 else said[:260].rsplit(" ", 1)[0] + "."
        return ""
    text = re.sub(r"```.*?```|<[^>]+>|!\[[^\]]*\]\([^)]*\)|\[\]\([^)]*\)", "", text, flags=re.DOTALL)
    for part in re.split(r"\n\s*\n", text):
        lines = [re.sub(r"^#+ .*", "", x).strip() for x in part.splitlines()]
        line = re.sub(r"[*_`>]+", "", re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", " ".join(x for x in lines if x))).strip()
        if len(line.split()) >= 6 and not re.match(r"[|\-\d]", line):
            sentences = re.split(r"(?<=[.!?])\s+", line)
            said = sentences[0] if len(sentences) == 1 or len(sentences[0]) > 110 else " ".join(sentences[:2])
            return said if len(said) <= 260 else said[:260].rsplit(" ", 1)[0] + "."
    return ""


def my_projects() -> str:
    """The user's projects, latest first: which there are and when each was last worked on. For "how are my projects going", "what did I work on last"."""
    every = sorted(folders.projects().values(), key=folders.last_worked_on, reverse=True)
    if not every:
        return "I can't find any projects."
    lately = [p for p in every if time.time() - folders.last_worked_on(p) < 14 * 86400][:5] or every[:3]
    days = {}
    for p in lately:
        days.setdefault(_ago(folders.last_worked_on(p)), []).append(called(p))
    said = "; ".join(f"{', '.join(names[:-1]) + ' and ' + names[-1] if len(names) > 1 else names[0]} {when}" for when, names in days.items())
    busy = [j["name"] for j in running()]
    waiting = [j["name"] for j in _jobs().values() if j["state"] == "done" and Path(j["copy"]).is_dir()]
    return (f"You have {len(every)} projects. Lately you've worked on {said}." + (f" Claude Code is busy in {busy[0]}." if busy else "")
            + (f" Its changes to {waiting[-1]} are waiting for you." if waiting else ""))


_news_at = 0.0          # when they last heard how a project stands


def project_news(project: str, about: bool = False) -> str:
    """How one of the user's own projects stands: when they last worked on it and on what, what isn't committed, and what Claude Code did there. For "what's going on in Intazaam", "tell me about Orbis".

    project: the project's name
    about: true to say what the project is as well
    """
    folder = folders.resolve(project) or named_in(project)
    if folder is None:
        return f"Error: I can't find a project called '{project}'.{folders.suggest(project)}"
    global _news_at
    _news_at = time.time()
    name, said, job = called(folder), [], latest_for(folder)
    if str(about).lower() in ("true", "1", "yes"):
        purpose = _purpose(folder)
        said.append(purpose if purpose else f"I can't find a description of {name} in its folder.")
    top = _git(folder, "rev-parse", "--show-toplevel")
    if top.returncode == 0 and Path(top.stdout.strip()).resolve() == Path(folder).resolve():
        last = _git(folder, "log", "-1", "--no-merges", "--format=%ct%x09%s").stdout.strip()
        if last:
            when, _, subject = last.partition("\t")
            subject = re.sub(r"^(?:feat|fix|chore|docs|refactor|style|test|perf|build|ci)(?:\([^)]*\))?!?:\s*", "", subject).rstrip(".")
            said.append(f"The last work saved in {name} was {_ago(float(when))}: {subject}.")
        loose = len([x for x in _git(folder, "status", "--porcelain").stdout.splitlines() if x.strip()])
        said.append("A great many files there aren't committed." if loose > 200 else f"{_files(loose).capitalize()} {'has' if loose == 1 else 'have'} changes you haven't committed." if loose else "Everything is committed.")
    else:
        try:
            newest = folders.last_worked_on(folder)
        except OSError:
            newest = 0
        said.append(f"You last worked on {name} {_ago(newest)}. It has no git history, so I can't say what changed." if newest else f"{name} is empty.")
    if job and job["state"] == "running":
        said.append("Claude Code is working on it right now.")
    elif job and job["state"] == "done":
        said.append("Claude Code's changes are waiting for you to bring them in.")
    return " ".join(said)


def understand(text: str):
    """(tool, arguments) when this is plainly about coding work for Claude Code, else None."""
    said = (text or "").strip()
    handed = re.search(rf"[\s,]+(?:and |then )*(?:send|give|hand|pass) (?:it|this|that) (?:over )?to {_CLAUDE}[\s.?!]*$", said, re.IGNORECASE)
    if handed:
        said = said[:handed.start()]
    waiting = _pick(0, "done", "failed", "stopped")
    # "Cloud" is how Claude is often heard; with a job about, it is him and not the weather
    about_claude = re.search(r"\b(?:claude|clod|claud)\b|\bcloud code\b|\bcoding jobs?\b", said, re.IGNORECASE) or (
        _fresh() and re.search(r"\bcloud\b(?! (?:storage|computing|flare|cover|server|provider|service)s?)", said, re.IGNORECASE)
        and not re.search(r"\b(?:weather|rain\w*|sky|google|aws|azure)\b", said, re.IGNORECASE)) or handed
    task = _RE_LEAD.sub("", said)
    low = said.lower().strip(" .!?")
    if about_claude or waiting:
        them = r"(?:it|them|that|those|(?:the|its|his|claude'?s?|these|those) (?:changes?|work|fix|code))"
        not_yet = re.search(r"\b(?:before|don'?t|do not|not yet|wait|until|after)\b", low)
        if not not_yet and re.search(rf"\b(?:bring|merge|pull) {them}(?: in| into\b.*)?$|\bmerge claude'?s?\b", low) and waiting:
            return "finish_coding_job", {"keep": True}
        if re.search(r"\b(?:throw away|discard|bin|scrap) (?:the |its |claude'?s? )?(?:changes?|work|fix|code)\b|\bthrow (?:it|them) away\b", low) and waiting:
            return "finish_coding_job", {"keep": False}
    if _RE_MY_PROJECTS.search(low):
        return "my_projects", {}
    if _RE_WHEN_DONE.search(low) and _RE_OPEN_IT.search(low) and len(low.split()) <= 14:
        if _pick(0, "running"):
            return "show_when_done", {}
        if waiting and _fresh():
            return "show_project", {"project": waiting["name"]}
    other = re.match(r"^(?:(?:and|so|ok|okay|alright|alfred|then)[\s,]+)*(?:what|how) about (?:my |the )?(.{3,40})$", low)
    if other and time.time() - _news_at < 180:
        # "How is Hop going?" - "And what about Intazaam?"
        asked = _asked_about(f"how is {re.sub(r' (?:project|app)$', '', other.group(1))} project going")
        if asked:
            return "project_news", {"project": asked.name}
    me = _own_first_name()
    if me and re.search(rf"\bhow(?:'s| is) {re.escape(me)}\b(?! portfolio)", low):
        return None             # the person, not "mihir-portfolio"
    project = named_in(said)
    seen = _wants_to_see(task, project)
    if seen:
        return seen
    if waiting and project is not None and Path(waiting["project"]) == Path(project) and re.search(r"\bbefore (?:you|we|i|it)\b.*\b(?:bring|brought|merge|pull)", low):
        return "show_project", {"project": project.name}        # the "show me" was lost: nothing else comes before bringing it in
    from tools import show_project
    showing = show_project.now_showing()
    if showing and re.match(r"^(?:stop|close|quit|shut down|end|kill)\b", task, re.IGNORECASE) and (
            project is not None and project.name == showing["name"] or re.search(r"\b(?:project|preview|demo|game|dev server|local server|site|website)$", low)):
        return "stop_showing", {}
    if about_claude:
        if re.search(r"\b(?:stop|cancel|kill)\b", low) and len(low.split()) <= 6:
            return "coding_jobs", {"action": "stop"}
        if re.search(r"^(?:how|what|is|has|did|where|any|check|show)\b", low) and re.search(
                r"\b(?:getting on|doing|going|done|finish\w*|progress|status|update|news|ready|said|say|did|change\w*|jobs?)\b", low) and not named_in(low):
            return "coding_jobs", {"action": "check"}
        more = re.match(rf"^(?:(?:alfred|please|and|now)[\s,]+)*(?:tell|ask) {_CLAUDE} (?:to )?(?:also |that )?(.+)", said, re.IGNORECASE)
        if more and waiting and not named_in(said):
            return "continue_coding_job", {"message": more.group(1).strip()}
    if project is not None and (_RE_HOW_IS_IT.search(low) or _RE_WHAT_IS_IT.search(low)) and not _RE_NOT_CODE.search(low) and (
            Path(project) != folders.JARVIS_ROOT or "project" in low):
        return "project_news", {"project": project.name, **({"about": True} if _RE_WHAT_IS_IT.search(low) else {})}
    if said.endswith("?") and not re.search(r"\b(?:can|could|will|would) you\b", low):
        return None
    if project is None and _RE_SURE.match(task) or project is None and _RE_LIKELY.match(task) and not _RE_NOT_CODE.search(task):
        # "Add a dark mode to Leadline": a coding verb, and a name that sounds like one of theirs at the end
        last = re.search(r"\b(?:in|to|on|for) ((?:[\w'-]+ ){0,2}[\w'-]+)[\s.?!]*$", task)
        named = _asked_about(f"how is {last.group(1)} going") if last and len(last.group(1)) >= 5 else None
        project = named
    if project is None:
        # Nothing named, but it is in front of them: "add a robot to play when I'm alone"
        here = _at_hand()
        if here is None or len(task.split()) < 4 or _RE_NOT_CODE.search(task) or _RE_OTHER_THINGS.search(task) or not (_RE_SURE.match(task) or _RE_LIKELY.match(task)):
            return None
        return give(here, task[:1].upper() + task[1:])
    if _pick(0, "running") and _same_work(task, _pick(0, "running")["task"]):
        return "coding_jobs", {"action": "check"}       # asked again while it is being done
    beyond = [w for w in re.findall(r"[a-z]{2,}", task.lower())[1:] if w not in ("my", "the", "project", "app", "repo", "please", "it", "in", "on", "for")
              and w not in project.name.lower() and difflib.SequenceMatcher(None, w, project.name.lower()).ratio() < 0.75]
    if not beyond:
        return None         # "update intazaam": how? The agent asks
    if _RE_SURE.match(task) or (_RE_LIKELY.match(task) and not _RE_NOT_CODE.search(task)) or (about_claude and task != said):
        return give(project, task[:1].upper() + task[1:])
    return None
