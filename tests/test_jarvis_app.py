"""The app window's promise: nothing is left running once JARVIS is closed.

No window is opened here and the real JARVIS is never touched: a small stand-in server runs on its own port.
"""
import importlib
import subprocess
import sys
import threading
import time

import pytest

from test_security import client, web_app  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows app")

STAND_IN = """
import http.server, os, sys, threading
port, mode = int(sys.argv[1]), sys.argv[2]
if mode == "taken": sys.exit(3)
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, body):
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        self.reply(b'{"token": "t"}' if self.path == "/api/session-token" else b'{"jobs": ["install VLC"]}')
    def do_POST(self):
        self.reply(b"{}")
        if mode == "ok" and self.headers.get("X-Alfred-Token") == "t": threading.Timer(.1, os._exit, (0,)).start()
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
"""


@pytest.fixture
def app(monkeypatch):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert port != 8000
    monkeypatch.setenv("JARVIS_APP_PORT", str(port))
    import jarvis_app
    module = importlib.reload(jarvis_app)
    module.BACKEND = [sys.executable, "-c", STAND_IN, str(port)]
    module.STOP_SECONDS = 1
    return module


def _started(app, mode):
    app.BACKEND.append(mode)
    server = app.Server()
    server.start()
    end = time.time() + 15
    while not server.is_up() and time.time() < end:
        time.sleep(0.05)
    assert server.is_up()
    return server


@pytest.mark.parametrize("mode", ["ok", "ignores the request"])
def test_closing_always_ends_the_server(app, mode):
    server = _started(app, mode)
    assert server.unfinished_work() == ["install VLC"]
    server.stop()
    assert server.has_ended() and not server.is_up()


def test_attaching_never_starts_a_second_server(app):
    first = _started(app, "ok")
    second = app.Server()
    second.start()
    assert second.process is None
    second.stop()                   # closing the window turns that one off as well
    first.process.wait(5)


def test_only_our_own_server_is_ever_ended_by_force(app):
    other = _started(app, "ignores the request")      # some other program on the port
    try:
        app._end_other_server()
        assert not other.has_ended()
    finally:
        other.process.kill()


def test_a_tied_process_ends_with_its_owner():
    owner = subprocess.run([sys.executable, "-c", (
        "import subprocess, sys, os, jarvis_app\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], creationflags=0x08000000)\n"
        "assert jarvis_app.tie_to_this_process(p); print(p.pid, flush=True); os._exit(1)")], capture_output=True, text=True, timeout=20)
    import psutil
    pid = int(owner.stdout)
    end = time.time() + 5
    while psutil.pid_exists(pid) and time.time() < end:
        time.sleep(0.05)
    assert not psutil.pid_exists(pid)


def test_shutdown_needs_the_session_token(client):  # noqa: F811
    assert client.post("/api/shutdown").status_code == 403


def test_shutdown_stops_everything_then_exits(web_app, monkeypatch):  # noqa: F811
    import types
    from tools import terminal_tools
    done = []
    fake_exit = types.SimpleNamespace(**{n: getattr(web_app.os, n) for n in ("path", "getenv")}, _exit=lambda code: done.append("exit"))
    monkeypatch.setattr(web_app, "os", fake_exit)
    monkeypatch.setattr(web_app.threading, "Timer", lambda *a: types.SimpleNamespace(start=lambda: done.append("deadline")))
    camera = threading.Thread(target=lambda: None)
    camera.start()
    engine = types.SimpleNamespace(_running=True, _daemon_thread=camera)
    monkeypatch.setitem(sys.modules, "security_engine", engine)

    def broken():
        raise RuntimeError("no sound device")
    monkeypatch.setitem(sys.modules, "voice_engine", types.SimpleNamespace(stop_speaking=broken))
    monkeypatch.setattr(terminal_tools, "running_jobs", lambda: [types.SimpleNamespace(number=4)])
    monkeypatch.setattr(terminal_tools, "background_jobs", lambda action, job: done.append((action, job)))
    root = web_app._ROOT
    ended = []

    def process(name, *cmdline):
        return types.SimpleNamespace(info={"name": name}, cmdline=lambda: list(cmdline), cwd=lambda: root, kill=lambda: ended.append(name))
    monkeypatch.setattr(web_app.psutil, "process_iter", lambda _: [      # never the real list: his notch may be open
        process("pythonw.exe", "pythonw.exe", root + "\\desktop_island.py"), process("python.exe", "python.exe", "other.py"), process("chrome.exe", "desktop_island.py")])
    web_app._shut_down_everything()
    assert done == ["deadline", ("stop", 4), "exit"]
    assert ended == ["pythonw.exe"] and engine._running is False


def test_starting_him_does_not_load_the_camera_models():
    """They cost 6 to 10 seconds, and he has to be listening before that."""
    out = subprocess.run([sys.executable, "-c", (
        "import sys, vision_engine as v\n"
        "assert not {'torch', 'ultralytics', 'mediapipe'} & set(sys.modules), 'loaded at import'\n"
        "calls = []\n"
        "v._load_uniface = v._load_hand_landmarker = lambda: None\n"
        "v._load_yolo = lambda: calls.append(1)\n"
        "v.load_models(); v.load_models(); assert calls == [1]\n"
        "v.start_vision_daemon(); v._thread.join(5); assert not v.is_active()      # no model: off again, not stuck on\n")],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("arguments, comes_forward", [([], True), (["--minimised"], False)])
def test_windows_starting_him_twice_leaves_the_window_alone(app, monkeypatch, arguments, comes_forward):
    import types
    raised = []
    monkeypatch.setattr(sys, "argv", ["jarvis_app.py", *arguments])
    monkeypatch.setattr(app, "_open_window", lambda: 1)
    monkeypatch.setattr(app, "_kernel32", types.SimpleNamespace(CreateMutexW=lambda *a: 1, WaitForSingleObject=lambda *a: 0x102))
    monkeypatch.setattr(app, "_user32", types.SimpleNamespace(IsIconic=lambda h: 0, SetForegroundWindow=raised.append))
    assert app._claim() is False
    assert bool(raised) is comes_forward
