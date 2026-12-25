import importlib.util
import os
import sys
import time
import types
from unittest.mock import MagicMock

import pytest

import shared
from tools import core_tools, developer_tools


# ── Event bus fan-out ──

def test_broadcaster_delivers_every_event_to_every_subscriber():
    bus = shared.EventBroadcaster()
    a, b = bus.subscribe(), bus.subscribe()
    bus.put({"type": "state", "value": "idle"})
    assert a.get_nowait() == {"type": "state", "value": "idle"}
    assert b.get_nowait() == {"type": "state", "value": "idle"}

    bus.unsubscribe(a)
    bus.put({"type": "state", "value": "speaking"})
    assert a.empty()
    assert b.get_nowait()["value"] == "speaking"


def test_broadcaster_drops_oldest_when_subscriber_is_full():
    bus = shared.EventBroadcaster(maxsize=2)
    q = bus.subscribe()
    for i in range(3):
        bus.put(i)
    assert [q.get_nowait(), q.get_nowait()] == [1, 2]


# ── Confirmation gate for dangerous tools ──

@pytest.fixture
def gated_tool(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(core_tools, "_ALWAYS_FILE", str(tmp_path / "always_allowed.json"))
    monkeypatch.setitem(core_tools.TOOL_REGISTRY, "run_terminal_command",
                        lambda command, cwd="": calls.append(command) or f"ran {command}")
    monkeypatch.setattr(core_tools, "_pending_action", None)
    return calls


def test_gated_tool_does_not_run_without_confirmation(gated_tool):
    res = core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert res.startswith("CONFIRMATION REQUIRED")
    assert gated_tool == []
    assert core_tools.has_pending_action()


def test_confirm_runs_pending_tool_once(gated_tool):
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert core_tools.handle_confirmation_reply("Confirm.") == "ran echo hi"
    assert gated_tool == ["echo hi"]
    assert core_tools.handle_confirmation_reply("confirm") is None  # not replayable


def test_cancel_discards_pending_tool(gated_tool):
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert core_tools.handle_confirmation_reply("cancel").startswith("Cancelled")
    assert gated_tool == []
    assert not core_tools.has_pending_action()


def test_unrelated_reply_leaves_action_pending(gated_tool):
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert core_tools.handle_confirmation_reply("what's the weather") is None
    assert core_tools.has_pending_action()


def test_pending_action_expires(gated_tool, monkeypatch):
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    real_time = time.time
    monkeypatch.setattr(core_tools.time, "time", lambda: real_time() + 10_000)
    assert core_tools.handle_confirmation_reply("confirm") is None
    assert gated_tool == []


def test_safe_tool_runs_immediately(monkeypatch):
    monkeypatch.setitem(core_tools.TOOL_REGISTRY, "get_battery_status", lambda: "90%")
    assert core_tools.execute_tool("get_battery_status", {}) == "90%"


# ── Terminal backstop patterns ──

@pytest.mark.parametrize("cmd", [
    "format c:", "diskpart", "rd /s /q C:\\", "Remove-Item -Recurse -Force $env:USERPROFILE",
    "dd if=/dev/zero of=/dev/sda", "echo x && format d: /q",
])
def test_catastrophic_commands_blocked(cmd):
    assert developer_tools._is_blocked_command(cmd)


@pytest.mark.parametrize("cmd", [
    "git log --format=%H -n 1", "npm run build", "python -m pytest -q", "del build\\out.txt",
])
def test_normal_commands_allowed(cmd):
    assert not developer_tools._is_blocked_command(cmd)


# ── Web API guard ──

@pytest.fixture(scope="module")
def web_app():
    # web/app.py imports the full voice/vision runtime via `alfred`; stub it out.
    saved = sys.modules.get("alfred")
    sys.modules["alfred"] = types.SimpleNamespace(main_loop=lambda: None)
    try:
        path = os.path.join(os.path.dirname(__file__), "..", "web", "app.py")
        spec = importlib.util.spec_from_file_location("alfred_web_app", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        if saved is None:
            sys.modules.pop("alfred", None)
        else:
            sys.modules["alfred"] = saved


@pytest.fixture
def client(web_app):
    from fastapi.testclient import TestClient
    return TestClient(web_app.app)


def test_post_without_token_is_rejected(client):
    assert client.post("/api/incidents/clear").status_code == 403


def test_text_plain_csrf_to_command_is_rejected(client):
    res = client.post("/api/command", content='{"command": "run calc"}',
                      headers={"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert res.status_code == 403


def test_post_with_token_is_accepted(client, web_app):
    res = client.post("/api/incidents/clear", headers={"X-Alfred-Token": web_app.SESSION_TOKEN})
    assert res.status_code == 200


def test_foreign_host_is_rejected(client):
    # DNS rebinding: attacker domain resolving to 127.0.0.1
    assert client.get("/api/session-token", headers={"Host": "attacker.example:8000"}).status_code == 403


def test_session_token_not_readable_cross_origin(client):
    res = client.get("/api/session-token", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers


def test_session_token_readable_by_hud_origin(client, web_app):
    res = client.get("/api/session-token", headers={"Origin": "http://localhost:5173"})
    assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert res.json()["token"] == web_app.SESSION_TOKEN


def test_command_endpoint_runs_with_token(client, web_app, monkeypatch):
    import llm_engine
    import persona_engine
    persona = types.SimpleNamespace(display_name="Alfred")
    monkeypatch.setattr(llm_engine, "generate_response", MagicMock(return_value="Very good, sir."))
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: persona)
    monkeypatch.setattr(persona_engine, "extract_persona_name", lambda text: None)
    monkeypatch.setitem(sys.modules, "voice_engine", types.SimpleNamespace(speak=lambda text: None))

    res = client.post("/api/command", json={"command": "status report"},
                      headers={"X-Alfred-Token": web_app.SESSION_TOKEN})
    assert res.status_code == 200
    assert res.json()["reply"] == "Very good, sir."


def test_lockdown_route_registered_once(web_app):
    routes = [r for r in web_app.app.routes if getattr(r, "path", "") == "/api/focus/lockdown"]
    assert len(routes) == 1


def test_generate_response_handles_confirmation(gated_tool):
    import llm_engine
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert llm_engine.generate_response("confirm") == "ran echo hi"
    assert gated_tool == ["echo hi"]


def test_approval_endpoint_reports_and_resolves_pending_action(client, web_app, gated_tool):
    token = {"X-Alfred-Token": web_app.SESSION_TOKEN}
    assert client.get("/api/approval").json()["pending"] is None

    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    pending = client.get("/api/approval").json()["pending"]
    assert pending["tool"] == "run_terminal_command"
    assert "echo hi" in pending["summary"]

    res = client.post("/api/approval", json={"decision": "confirm"}, headers=token)
    assert res.status_code == 200 and res.json()["result"] == "ran echo hi"
    assert gated_tool == ["echo hi"]
    assert client.get("/api/approval").json()["pending"] is None


def test_approval_endpoint_needs_token_and_valid_decision(client, web_app, gated_tool):
    core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
    assert client.post("/api/approval", json={"decision": "confirm"}).status_code == 403
    token = {"X-Alfred-Token": web_app.SESSION_TOKEN}
    assert client.post("/api/approval", json={"decision": "yolo"}, headers=token).status_code == 400
    assert client.post("/api/approval", json={"decision": "cancel"}, headers=token).status_code == 200
    assert client.post("/api/approval", json={"decision": "cancel"}, headers=token).status_code == 409
    assert gated_tool == []


def test_always_allow_trusts_that_exact_command_only(client, web_app, gated_tool):
    token = {"X-Alfred-Token": web_app.SESSION_TOKEN}
    core_tools.execute_tool("run_terminal_command", {"command": "npm run build"})
    assert client.get("/api/approval").json()["pending"]["can_always"] is True
    res = client.post("/api/approval", json={"decision": "always"}, headers=token)
    assert res.json()["result"] == "ran npm run build"

    # Same exact call now runs straight away; a different one still asks
    assert core_tools.execute_tool("run_terminal_command", {"command": "npm run build"}) == "ran npm run build"
    assert core_tools.execute_tool("run_terminal_command", {"command": "npm run lint"}).startswith("CONFIRMATION REQUIRED")
    assert client.get("/api/approval").json()["trusted"] == 1

    client.post("/api/approval/forget", headers=token)
    assert client.get("/api/approval").json()["trusted"] == 0
    assert gated_tool == ["npm run build", "npm run build"]


def test_always_is_refused_for_dangerous_tools(monkeypatch, gated_tool):
    monkeypatch.setitem(core_tools.TOOL_REGISTRY, "shutdown_pc", lambda: "bye")
    core_tools.execute_tool("shutdown_pc", {})
    assert core_tools.pending_action_info()["can_always"] is False
    assert core_tools.allow_pending_always() is None
    assert core_tools.has_pending_action()


# ── /api/health ──

@pytest.fixture
def health(web_app, monkeypatch):
    """Replace every probe with a counting stub so no hardware is touched."""
    calls = {}
    results = {}

    def stub(check_id):
        def probe():
            calls[check_id] = calls.get(check_id, 0) + 1
            return results.get(check_id, {"ok": True, "detail": f"{check_id} fine", "fix": None})
        return probe

    monkeypatch.setattr(web_app, "HEALTH_CHECKS",
                        [(cid, label, stub(cid)) for cid, label, _ in web_app.HEALTH_CHECKS])
    monkeypatch.setitem(web_app._health_cache, "payload", None)
    return types.SimpleNamespace(calls=calls, results=results)


def test_health_is_open_and_matches_contract(client, health):
    res = client.get("/api/health")  # no token: GET is a safe method
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert [c["id"] for c in body["checks"]] == [
        "memory", "tts", "groq", "calendar", "telegram", "microphone", "camera"]
    for c in body["checks"]:
        assert set(c) == {"id", "label", "ok", "detail", "fix"}
        assert isinstance(c["label"], str) and isinstance(c["detail"], str)


def test_health_reports_failure_with_fix(client, health):
    health.results["calendar"] = {"ok": False, "detail": "Token revoked.",
                                  "fix": r"venv\Scripts\python google_calendar_auth.py"}
    body = client.get("/api/health").json()
    assert body["ok"] is False
    cal = next(c for c in body["checks"] if c["id"] == "calendar")
    assert cal["ok"] is False and "google_calendar_auth.py" in cal["fix"]


def test_health_probe_exception_becomes_failed_check(client, web_app, health, monkeypatch):
    def boom():
        raise RuntimeError("driver exploded")
    checks = list(web_app.HEALTH_CHECKS)
    checks[5] = ("microphone", "Microphone", boom)
    monkeypatch.setattr(web_app, "HEALTH_CHECKS", checks)
    mic = next(c for c in client.get("/api/health").json()["checks"] if c["id"] == "microphone")
    assert mic["ok"] is False and "driver exploded" in mic["detail"]


def test_health_is_cached(client, web_app, health, monkeypatch):
    client.get("/api/health")
    client.get("/api/health")
    assert health.calls["microphone"] == 1
    monkeypatch.setitem(web_app._health_cache, "at", 0.0)  # expire the cache
    client.get("/api/health")
    assert health.calls["microphone"] == 2


def test_health_rejects_unsafe_method_without_token(client, health):
    assert client.post("/api/health").status_code == 403


def test_calendar_revoked_token_reports_reauth(monkeypatch, tmp_path, capsys):
    from tools import calendar_tools
    token = tmp_path / "token.json"
    token.write_text("{}")
    monkeypatch.setattr(calendar_tools, "TOKEN_PATH", str(token))
    monkeypatch.setattr(calendar_tools, "_auth_error", None)
    calendar_tools._record_auth_error(Exception("invalid_grant: Token has been expired or revoked."))
    assert "google_calendar_auth.py" in capsys.readouterr().out

    status = calendar_tools.get_calendar_auth_status()
    assert status["ok"] is False and "revoked" in status["detail"]
    assert calendar_tools._get_service() is None  # no retry against a dead token

    os.utime(token, (1, 1))  # re-auth rewrites token.json, which clears the error
    assert calendar_tools._known_auth_error() is None


# ── Learned facts ──

def test_facts_api_lists_deletes_and_restores(client, web_app):
    import memory_engine
    auth = {"X-Alfred-Token": web_app.SESSION_TOKEN}
    fid = memory_engine.add_user_fact("Has a cat named Miso.", quote="I have a cat")
    fact = client.get("/api/facts").json()["facts"][0]
    assert fact["id"] == fid and fact["quote"] == "I have a cat"
    assert client.delete(f"/api/facts/{fid}").status_code == 403  # needs the session token
    assert client.delete(f"/api/facts/{fid}", headers=auth).json() == {"success": True}
    assert memory_engine.get_user_facts() == []
    assert client.post("/api/facts", json=fact, headers=auth).status_code == 200
    assert memory_engine.get_user_facts()[0]["quote"] == "I have a cat"
    assert client.post("/api/facts", json={"fact": " "}, headers=auth).status_code == 400


# ── The notch ──

@pytest.fixture
def notch(web_app, monkeypatch, tmp_path):
    state = types.SimpleNamespace(opened=0, closed=0)
    monkeypatch.setattr(web_app, "_NOTCH_CHOICE", str(tmp_path / "notch.json"))
    monkeypatch.setattr(web_app, "_open_notch", lambda: setattr(state, "opened", state.opened + 1) or True)
    monkeypatch.setattr(web_app, "_close_notch", lambda: setattr(state, "closed", state.closed + 1))
    state.auth = {"X-Alfred-Token": web_app.SESSION_TOKEN}
    return state


def test_the_notch_comes_out_by_itself_until_it_is_put_away(client, web_app, notch):
    assert web_app._notch_wanted()                      # nobody has chosen yet
    assert client.post("/api/island/close", headers=notch.auth).json()["status"] == "closed"
    assert notch.closed == 1 and not web_app._notch_wanted()
    assert client.post("/api/island/launch", headers=notch.auth).json()["status"] == "launched"
    assert notch.opened == 1 and web_app._notch_wanted()
    (open(web_app._NOTCH_CHOICE, "w")).write("not json")
    assert web_app._notch_wanted()


def test_only_the_page_itself_can_move_the_notch_or_open_a_sign_in(client, notch, monkeypatch):
    from tools import calendar_tools
    monkeypatch.setattr(calendar_tools, "sign_in", lambda: "I've opened Google's page.")
    for path in ("/api/island/close", "/api/island/launch", "/api/calendar/sign-in", "/api/spotify/control"):
        assert client.post(path).status_code == 403
    assert notch.closed == notch.opened == 0
    assert "opened" in client.post("/api/calendar/sign-in", headers=notch.auth).json()["said"]


def test_the_music_buttons(client, notch, monkeypatch):
    from tools import core_tools
    done = []
    monkeypatch.setattr(core_tools, "spotify_pause", lambda: done.append("pause") or "Paused.")
    monkeypatch.setattr(core_tools, "spotify_skip", lambda: "Could not skip: no active device")
    assert client.post("/api/spotify/control", json={"action": "pause"}, headers=notch.auth).json()["ok"] is True and done == ["pause"]
    assert client.post("/api/spotify/control", json={"action": "next"}, headers=notch.auth).json()["ok"] is False
    assert client.post("/api/spotify/control", json={"action": "format c:"}, headers=notch.auth).status_code == 400


def test_the_notch_hears_of_the_coding_job_without_its_code(client, monkeypatch):
    from tools import coding_jobs
    job = {"name": "Intazaam", "state": "running", "started": 1.0, "ended": None, "task": "secret plan", "copy": "C:/x", "log": "def f(): pass"}
    monkeypatch.setattr(coding_jobs, "running", lambda: [job])
    assert client.get("/api/coding/now").json()["job"] == {"name": "Intazaam", "state": "running", "started": 1.0, "ended": None}
    monkeypatch.setattr(coding_jobs, "running", lambda: [])
    monkeypatch.setattr(coding_jobs, "_fresh", lambda: {**job, "state": "done", "ended": 5.0})
    assert client.get("/api/coding/now").json()["job"] is None      # finished long ago


@pytest.mark.parametrize("window, box, hides", [("Chrome_WidgetWin_1", (0, 0, 1920, 1080), True), ("Chrome_WidgetWin_1", (-8, -8, 1928, 1040), False),
                                                ("Progman", (0, 0, 1920, 1080), False)])
def test_the_notch_steps_aside_for_a_film(monkeypatch, window, box, hides):
    import desktop_island

    class User32:
        def GetForegroundWindow(self):
            return 1

        def GetClassNameW(self, _h, name, _n):
            name.value = window

        def GetWindowRect(self, _h, rect):
            r = rect._obj
            r.left, r.top, r.right, r.bottom = box
    monkeypatch.setattr(desktop_island, "user32", User32())
    api = next(v for v in vars(desktop_island).values() if isinstance(v, type) and hasattr(v, "_full_screen"))
    assert api._full_screen(types.SimpleNamespace(_mon_rect=box, _mon_box=(0, 0, 1920, 1080))) is hides
