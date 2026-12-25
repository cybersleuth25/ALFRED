"""Coding work handed to Claude Code: always in a copy, never pushed, and in the project only when the user says so."""
import json
import subprocess
import sys
import time

import pytest

import agent_brain
import llm_engine
from tools import coding_jobs, core_tools, folders, terminal_tools

FAKE = '''
import json, pathlib, subprocess, sys, time
said = sys.stdin.read()
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s1"}), flush=True)
if "wait" in said:
    time.sleep(30)
if "nothing" not in said:
    p = pathlib.Path("app.py"); p.write_text(p.read_text() + f"# {said}\\n")
if "commit" in said:
    subprocess.run(["git", "commit", "-qam", "work"])
print(json.dumps({"type": "result", "is_error": "fail" in said, "session_id": "s1", "result": "**Done**, and the tests pass.\\n\\nDetails: `app.py`"}))
'''


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def shop(tmp_path, monkeypatch):
    project = tmp_path / "Bakery"
    project.mkdir()
    (project / "app.py").write_text("x = 1\n")
    git(project, "init", "-q", "-b", "main")
    for k, v in (("user.name", "t"), ("user.email", "t@t"), ("core.autocrlf", "false")):
        git(project, "config", k, v)
    git(project, "add", "-A")
    git(project, "commit", "-qm", "start")
    fake = tmp_path / "fake.py"
    fake.write_text(FAKE)
    monkeypatch.setattr(coding_jobs, "JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(coding_jobs, "_loaded", None)
    monkeypatch.setattr(coding_jobs, "_live", {})
    monkeypatch.setattr(coding_jobs, "_claude", lambda: "claude.exe")
    monkeypatch.setattr(coding_jobs, "_command", lambda job: [sys.executable, str(fake)])
    monkeypatch.setattr(folders, "projects", lambda: {"bakery": project})
    monkeypatch.setattr(core_tools, "_pending_action", None)
    news = []
    monkeypatch.setattr(terminal_tools, "_announce", news.append)
    yield project, news
    coding_jobs.stop_all()
    core_tools._pending_action = None


def ended(news=None, count=1):
    end = time.time() + 20
    while time.time() < end and (coding_jobs.running() or (news is not None and len(news) < count)):
        time.sleep(0.05)
    assert not coding_jobs.running()


def test_nothing_starts_before_a_yes(shop):
    project, news = shop
    asked = core_tools.execute_tool("start_coding_job", {"project": "bakery", "task": "Fix the bug"})
    assert asked.startswith("CONFIRMATION REQUIRED") and "Bakery: Fix the bug" in asked
    assert not coding_jobs._jobs() and "alfred" not in git(project, "branch")
    assert "I'll tell you when it's done" in core_tools.handle_confirmation_reply("go ahead")
    ended(news)


@pytest.mark.parametrize("tool", ["start_coding_job", "continue_coding_job", "finish_coding_job"])
def test_the_gate_covers_them_and_never_always(tool):
    assert tool in core_tools.CONFIRMATION_REQUIRED_TOOLS and tool not in core_tools.ALWAYS_ELIGIBLE_TOOLS


@pytest.mark.parametrize("words", ["fix it", "fix it and commit"])
def test_the_project_changes_only_when_brought_in(shop, words):
    project, news = shop
    coding_jobs.start_coding_job("bakery", words)
    ended(news)
    assert (project / "app.py").read_text() == "x = 1\n"
    assert "Done, and the tests pass. It changed 1 file" in news[0] and "Details" not in news[0] and "*" not in news[0]
    assert "1 file changed in Bakery, on main" in coding_jobs.finish_coding_job()
    assert words in (project / "app.py").read_text()
    assert "alfred" not in git(project, "branch") and len(git(project, "worktree", "list").splitlines()) == 1
    assert coding_jobs.finish_coding_job().startswith("Error")


def test_thrown_away_leaves_no_trace(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "fix it")
    ended(news)
    assert "as it was" in coding_jobs.finish_coding_job(keep="false")
    assert (project / "app.py").read_text() == "x = 1\n" and "alfred" not in git(project, "branch")


def test_the_users_own_unsaved_work_is_never_lost(shop):
    project, news = shop
    (project / "app.py").write_text("x = 1\nmine = 2\n")
    assert "haven't committed" in coding_jobs.start_coding_job("bakery", "fix it")
    ended(news)
    assert coding_jobs.finish_coding_job().startswith("Error: git wouldn't bring them in")
    assert (project / "app.py").read_text() == "x = 1\nmine = 2\n"


def test_a_clash_is_backed_out(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "fix it")
    ended(news)
    (project / "app.py").write_text("x = 1\nnewer = 3\n")
    git(project, "commit", "-qam", "newer")
    assert "clash" in coding_jobs.finish_coding_job()
    assert (project / "app.py").read_text() == "x = 1\nnewer = 3\n" and git(project, "status", "--porcelain") == ""
    assert coding_jobs._pick(0)["state"] == "done"      # still there to look at


def test_stopping_and_going_on(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "wait")
    while not list(coding_jobs._events(coding_jobs._pick(0))):
        time.sleep(0.05)
    assert "less than a minute" in coding_jobs.coding_jobs("check")
    assert "stopped" in coding_jobs.coding_jobs("stop")
    assert not news and coding_jobs._pick(0)["state"] == "stopped" and coding_jobs._pick(0)["session"] == "s1"
    coding_jobs.continue_coding_job("fix it now")
    ended(news)
    assert coding_jobs._pick(0)["state"] == "done"


def test_a_failure_is_said_plainly(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "fail")
    ended(news)
    assert news[0].startswith("Claude Code didn't finish in Bakery")


def test_the_list_survives_a_restart(shop, monkeypatch):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "fix it")
    ended(news)
    saved = json.loads((coding_jobs.JOBS_DIR / "jobs.json").read_text())
    saved["1"]["state"] = "running"
    (coding_jobs.JOBS_DIR / "jobs.json").write_text(json.dumps(saved))
    monkeypatch.setattr(coding_jobs, "_loaded", None)
    assert coding_jobs._pick(1)["state"] == "stopped"


def test_no_history_no_copy(shop, tmp_path, monkeypatch):
    plain = tmp_path / "Plain"
    plain.mkdir()
    monkeypatch.setattr(folders, "projects", lambda: {"plain": plain})
    assert "no git history" in coding_jobs.start_coding_job("plain", "fix it")


@pytest.mark.parametrize("push", [("push", "origin", "main"), ("-C", ".", "push", "origin", "main"), ("push", "--no-verify", "origin", "main"),
                                  ("push", "--no-verify", "{url}", "main")])
def test_git_itself_cannot_push_from_a_job(shop, tmp_path, push):
    project, _ = shop
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(project, "remote", "add", "origin", bare.as_posix())
    env = coding_jobs._env()
    r = subprocess.run(["git", *(p.format(url=bare.as_posix()) for p in push)], cwd=project, env=env, capture_output=True, text=True)
    assert r.returncode and git(bare, "branch") == ""
    (project / "app.py").write_text("x = 2\n")
    subprocess.run(["git", "commit", "-qam", "committing still works"], cwd=project, env=env, check=True)
    subprocess.run(["git", "fetch", "-q", "origin"], cwd=project, env=env, check=True)


def test_how_it_is_run(monkeypatch, tmp_path):
    monkeypatch.setattr(coding_jobs, "JOBS_DIR", tmp_path)
    monkeypatch.setattr(coding_jobs, "_claude", lambda: "claude.exe")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    command = coding_jobs._command({"project": "C:/p", "session": None})
    assert "bypassPermissions" not in command and "--dangerously-skip-permissions" not in command
    assert "--strict-mcp-config" in command and "Bash(git push *)" in command[command.index("--disallowed-tools") + 1]
    assert not [k for k in coding_jobs._env() if k.upper().startswith(("ANTHROPIC", "CLAUDE", "GROQ"))]


# ── What is said ──

@pytest.fixture
def named(monkeypatch, tmp_path):
    names = ["INTAZAAM", "mihir-portfolio", "Prtfolio", "Tic-Tac-Toe", "Bug", "Beacon"]
    monkeypatch.setattr(folders, "projects", lambda: {n.lower(): tmp_path / n for n in names})
    monkeypatch.setattr(coding_jobs, "_pick", lambda number, *states: None)


@pytest.mark.parametrize("said, project", [
    ("Alfred, fix the login bug in Intezam and add a test", "INTAZAAM"), ("add a dark mode to my portfolio", "mihir-portfolio"),
    ("build a leaderboard for tic tac toe", "Tic-Tac-Toe"), ("ask Claude to clean up the readme in Intazaam", "INTAZAAM"),
    ("can you fix the checkout in intazaam?", "INTAZAAM"), ("fix the crash in my beacon project", "Beacon")])
def test_coding_work_is_recognised(named, said, project):
    tool, args = coding_jobs.understand(said)
    assert tool == "start_coding_job" and args["project"] == project


@pytest.mark.parametrize("said", [
    "open intazaam", "run the tests in intazaam", "add a task to finish intazaam", "update intazaam", "I fixed the bug in Intazaam",
    "make a folder in intazaam", "write a song for me", "who is claude monet", "bring it in", "fix the bug", "remind me to fix the login in intazaam"])
def test_other_things_are_not(named, said):
    assert coding_jobs.understand(said) is None


@pytest.mark.parametrize("said, tool, args", [
    ("How is Claude getting on?", "coding_jobs", {"action": "check"}), ("stop Claude", "coding_jobs", {"action": "stop"}),
    ("okay bring it in", "finish_coding_job", {"keep": True}), ("bring the changes in", "finish_coding_job", {"keep": True}),
    ("throw away Claude's changes", "finish_coding_job", {"keep": False}), ("tell Claude to also add a test", "continue_coding_job", {"message": "add a test"})])
def test_following_up(monkeypatch, said, tool, args):
    monkeypatch.setattr(folders, "projects", lambda: {})
    monkeypatch.setattr(coding_jobs, "_pick", lambda number, *states: {"state": "done", "name": "Bakery", "project": "C:/Bakery", "task": "x"})
    assert coding_jobs.understand(said) == (tool, args)


def _with_job(monkeypatch, tmp_path, state="done", ago=60):
    now = time.time()
    monkeypatch.setattr(folders, "projects", lambda: {n.lower(): tmp_path / n for n in ("Tic-Tac-Toe", "INTAZAAM", "mihir-portfolio")})
    monkeypatch.setattr(coding_jobs, "_loaded", {1: {"number": 1, "name": "Tic-Tac-Toe", "project": str(tmp_path / "Tic-Tac-Toe"), "copy": str(tmp_path), "state": state,
                                                    "task": "Add a score counter to tic-tac-toe", "started": now - ago - 60, "ended": None if state == "running" else now - ago}})


@pytest.mark.parametrize("said, project", [
    # heard on 23 December, when he did something else each time
    ("Tick-Tack-Tock score counter before you bring it in.", "Tic-Tac-Toe"), ("Can you show me...", "Tic-Tac-Toe"), ("Alfred, how to start tiktok?", "Tic-Tac-Toe"),
    ("show me the project", "Tic-Tac-Toe"), ("run tic tac toe", "Tic-Tac-Toe"), ("let me see it", "Tic-Tac-Toe"), ("project dikhao", "Tic-Tac-Toe"),
    ("show me intazaam", "INTAZAAM"), ("show me my portfolio", "mihir-portfolio")])
def test_show_me_opens_the_project(monkeypatch, tmp_path, said, project):
    _with_job(monkeypatch, tmp_path)
    assert coding_jobs.understand(said) == ("show_project", {"project": project})


@pytest.mark.parametrize("said", ["show me where you're working", "show me what Claude is doing", "show me the changes", "show me the code"])
def test_show_me_the_work_opens_the_page(monkeypatch, tmp_path, said):
    _with_job(monkeypatch, tmp_path, "running")
    assert coding_jobs.understand(said) == ("show_coding_work", {})


@pytest.mark.parametrize("said", [
    "play it", "show me the weather", "show me my emails", "start the timer", "run a scan", "open tiktok", "run the tests in intazaam", "show me tasks in intazaam",
    "don't bring it in yet", "what's the cloud cover today", "see you later", "try again", "play that song"])
def test_show_me_something_else_is_left_alone(monkeypatch, tmp_path, said):
    _with_job(monkeypatch, tmp_path)
    assert coding_jobs.understand(said) is None


def test_cloud_is_claude_only_while_there_is_a_job(monkeypatch, tmp_path):
    _with_job(monkeypatch, tmp_path, "running")
    assert coding_jobs.understand("How is cloud getting on it?") == ("coding_jobs", {"action": "check"})
    _with_job(monkeypatch, tmp_path, "brought in", 90000)
    assert coding_jobs.understand("How is cloud getting on it?") is None


def test_the_work_page_follows_a_job(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "fix it")
    ended(news)
    seen = coding_jobs.view()
    assert seen["job"]["state"] == "done" and seen["jobs"][0]["name"] == "Bakery"
    changed = seen["job"]["files"][0]
    assert changed["name"] == "app.py" and changed["added"] == 1 and "+# fix it" in changed["lines"]
    coding_jobs.finish_coding_job()
    assert coding_jobs.view()["job"]["files"] == [changed]          # still to be read once it is in the project


def test_steps_are_read_from_the_log_as_it_grows(tmp_path):
    log = tmp_path / "log"
    say = lambda *parts: json.dumps({"type": "assistant", "message": {"content": list(parts)}}) + "\n"
    use = lambda name, **given: {"type": "tool_use", "name": name, "input": given}
    log.write_text(say(use("Read", file_path="C:/a/b/server.js")) + say({"type": "text", "text": "Found it."}) + '{"type": "assi')
    job = {"number": 990, "started": 1, "log": str(log)}
    assert [s["text"] for s in coding_jobs._steps(job)] == ["Reading server.js", "Found it."]
    log.write_text(say(use("Read", file_path="C:/a/b/server.js")) + say({"type": "text", "text": "Found it."}) + say(use("Bash", command="npm test"), use("Edit", file_path="ui.js")))
    assert [s["text"] for s in coding_jobs._steps(job)][2:] == ["Testing it", "Changing ui.js"]


def test_the_work_page_needs_the_token():
    from fastapi.testclient import TestClient
    from web import app as web_app
    client = TestClient(web_app.app)
    assert client.get("/api/coding").status_code == 403
    assert client.get("/api/coding", headers={web_app.TOKEN_HEADER: web_app.SESSION_TOKEN}).status_code == 200
    assert client.post("/api/coding", json={"action": "keep"}).status_code == 403


def test_the_whole_request_goes_to_claude_in_one_piece(named, monkeypatch):
    asked = []
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda *a: asked.append(a) or "CONFIRMATION REQUIRED: Shall I?")
    monkeypatch.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)
    assert llm_engine._generate_response_unlocked("Fix the login bug in Intazaam and add a test") == "Shall I?"
    assert asked == [("start_coding_job", {"project": "INTAZAAM", "task": "Fix the login bug in Intazaam and add a test"})]


def test_the_agent_has_the_tools_for_it():
    agent_brain.TOOLS._build()
    assert "start_coding_job" in agent_brain.pc_tools_for("there is a bug in the billing code")


def test_more_asked_while_it_works_is_done_next(shop):
    project, news = shop
    coding_jobs.start_coding_job("bakery", "first")
    if coding_jobs.running():
        assert "the moment it's done" in coding_jobs.continue_coding_job("second")
        ended(news, 2)
        assert "on to the next" in news[0]
        assert "# second" in (coding_jobs.Path(coding_jobs._pick(0)["copy"]) / "app.py").read_text()


def test_how_a_project_stands(shop):
    project, _ = shop
    assert coding_jobs.project_news("bakery") == "The last work saved in Bakery was today: start. Everything is committed."
    (project / "app.py").write_text("y")
    assert "1 file has changes you haven't committed." in coding_jobs.project_news("bakery")


def test_it_opens_by_itself_when_asked_to(shop, monkeypatch):
    from tools import show_project
    opened = []
    monkeypatch.setattr(show_project, "show_project", lambda *a: opened.append(a) or "Opening")
    _, news = shop
    coding_jobs.start_coding_job("bakery", "first")
    assert "the moment it's done" in coding_jobs.show_when_done()
    ended(news, 1)
    for _ in range(50):
        if opened:
            break
        time.sleep(0.1)
    assert opened == [("Bakery", True)] and "I'm opening it for you now" in news[0]
    assert coding_jobs.show_when_done().startswith("Error")
