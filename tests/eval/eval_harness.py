"""Shared plumbing for the router eval: load cases, instrument llm_engine, classify one turn.

`install(patcher, mock_llm=...)` patches llm_engine so a turn never touches the OS,
the network or persisted state, and records which route answered. `patcher` is
anything with monkeypatch's setattr/setitem (pytest's fixture, or live_eval's Patcher).

An outcome is one string:
  "tool:<name>"   first tool the turn sent to core_tools.execute_tool
  "route:<label>" a fast path that answered without a tool (canned, persona_switch,
                  study_start, confirmed, ...) or the LLM path taken (chat / agent)
  "dropped"       stt_guard threw the transcript away before routing
"""
import inspect
import json
import os
import sys
import time
import types
from unittest.mock import MagicMock

CASES_PATH = os.path.join(os.path.dirname(__file__), "cases.json")


def load_cases():
    with open(CASES_PATH, encoding="utf-8") as f:
        cases = json.load(f)["cases"]
    ids = [c["id"] for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    assert not dupes, f"duplicate case ids: {sorted(dupes)}"
    return cases


def _label(handler) -> str:
    """Readable name for a route handler: '_reply_canned' -> 'canned'."""
    name = getattr(handler, "__name__", "handler")
    if name != "handler":
        return name[len("_reply_"):] if name.startswith("_reply_") else name.lstrip("_")
    free = inspect.getclosurevars(handler).nonlocals
    if "push_name" in free:
        view = "globe" if free["push_name"] == "push_globe" else "mirror"
        return f"{view}_{'on' if free['visible'] else 'off'}"
    return free.get("tool_name") or free.get("log_name") or "handler"


class Recorder:
    def __init__(self):
        self.reset()

    def reset(self):
        self.calls = []        # (tool_name, kwargs) sent to execute_tool
        self.routes = []       # labels of handlers that produced the reply
        self.switches = []     # personas switched to
        self.confirm_runs = []  # gated calls run by a confirmation reply
        self.reply = None

    def outcome(self) -> str:
        if self.calls:
            return f"tool:{self.calls[0][0]}"
        if self.routes:
            return f"route:{self.routes[-1]}"
        return "route:none"

    def args(self) -> dict:
        if self.calls:
            return self.calls[0][1]
        if self.switches:
            return {"persona": self.switches[-1]}
        if self.confirm_runs:
            return {"tool": self.confirm_runs[0][0]}
        return {}


def install(patcher, mock_llm=True):
    """Instrument llm_engine. With mock_llm=False the chat/agent paths call the real LLM
    (live_eval) but every tool call is still intercepted."""
    import llm_engine
    import persona_engine
    import shared
    import tools
    from tools import core_tools

    rec = Recorder()

    def execute_tool(name, kwargs):
        rec.calls.append((name, dict(kwargs)))
        return "Mocked tool execution successful"

    patcher.setattr(core_tools, "execute_tool", execute_tool)
    patcher.setattr(core_tools, "_run_tool", lambda name, kwargs: rec.confirm_runs.append((name, dict(kwargs))) or "Ran (mocked).")
    patcher.setattr(core_tools, "_announce_pending", lambda: None)

    real_confirm = core_tools.handle_confirmation_reply

    def handle_confirmation_reply(text, *args, **kwargs):
        reply = real_confirm(text)
        if reply is not None:
            rec.routes.append("confirmed" if rec.confirm_runs else "cancelled")
        return reply

    patcher.setattr(core_tools, "handle_confirmation_reply", handle_confirmation_reply)

    # Persona: fixed test persona, switches recorded instead of written to disk.
    test_persona = types.SimpleNamespace(
        name="alfred", display_name="Alfred", honorific="sir", personality_prompt="",
        get_title=lambda user_name: f"Master {user_name}")
    patcher.setattr(persona_engine, "get_active_persona", lambda: test_persona)
    patcher.setattr(persona_engine, "switch_persona", lambda name, for_now=False: rec.switches.append(name) or f"Switched to {name}")

    # Lazily imported helpers that would start hardware, read mail or hit the network.
    study = types.ModuleType("study_mentor")
    study.activate = lambda: "Focus Mode activated (mocked)."
    study.deactivate = lambda: "Focus Mode deactivated (mocked)."
    study.is_active = MagicMock(return_value=False)
    routine = types.ModuleType("routine_engine")
    routine.match_voice_trigger = lambda text: None
    routine.create_routine_from_prompt = lambda prompt: {"name": "custom", "display_name": "Custom"}
    routine.execute_routine = lambda name: "Routine ran (mocked)."
    dev = types.ModuleType("tools.developer_tools")
    dev.discover_git_repositories = lambda: []
    email = types.ModuleType("tools.email_tools")
    email.triage_inbox = lambda max_count=5: "Inbox triaged (mocked)."
    cos = types.ModuleType("chief_of_staff")
    cos.get_spoken_chief_of_staff_briefing = lambda: "Dossier ready (mocked)."
    cos.get_quick_agenda = lambda day: f"Agenda for {day} (mocked)."
    orch = types.ModuleType("task_orchestrator")
    orch.orchestrate = lambda prompt, tts_callback=None: None
    for name, mod in [("study_mentor", study), ("routine_engine", routine), ("tools.developer_tools", dev),
                      ("tools.email_tools", email), ("chief_of_staff", cos), ("task_orchestrator", orch)]:
        patcher.setitem(sys.modules, name, mod)
    patcher.setattr(tools, "developer_tools", dev)
    patcher.setattr(tools, "email_tools", email)
    patcher.setattr(shared, "push_globe", lambda v: None)
    patcher.setattr(shared, "push_mirror_mode", lambda v: None)
    patcher.setattr(llm_engine, "get_status_report", lambda: "Status report (mocked).")
    patcher.setattr(llm_engine, "_auto_save_memory", lambda *a, **k: None)
    # Run as a script there is no test database: practice sentences ended up in his real memory
    patcher.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)

    # Label every fast-path handler so a tool-less reply still says which route answered.
    def labelled(handler):
        label = _label(handler)

        def wrapped(turn, match):
            reply = handler(turn, match)
            if reply is not None:
                rec.routes.append(label)
            return reply
        return wrapped

    for table in ("_PRELUDE_ROUTES", "_CALENDAR_ROUTES", "_FAST_PATH_ROUTES"):
        patcher.setattr(llm_engine, table, [(m, labelled(h)) for m, h in getattr(llm_engine, table)])

    real_direct = llm_engine._route_direct_address

    def route_direct_address(turn):
        reply = real_direct(turn)
        if reply is not None:
            rec.routes.append("direct_address")
        return reply

    patcher.setattr(llm_engine, "_route_direct_address", route_direct_address)

    real_chat, real_agent = llm_engine._chat_path, llm_engine._agent_path

    def chat_path(turn):
        rec.routes.append("chat")
        return real_chat(turn) if not mock_llm else "Chat reply (mocked)."

    def agent_path(turn):
        rec.routes.append("agent")
        return real_agent(turn) if not mock_llm else "Agent reply (mocked)."

    patcher.setattr(llm_engine, "_chat_path", chat_path)
    patcher.setattr(llm_engine, "_agent_path", agent_path)
    rec.study = study
    return rec


def run_case(case: dict, rec: Recorder) -> Recorder:
    """Feed one transcript through stt_guard and llm_engine.generate_response."""
    import llm_engine
    import shared
    import stt_guard
    from tools import core_tools

    rec.reset()
    llm_engine._conversation_history.clear()
    llm_engine._personal_at = 0.0
    state = case.get("state", {})
    shared.awaiting_study_confirmation = bool(state.get("awaiting_focus_confirmation"))
    shared.focus_mode_active = False
    rec.study.is_active.return_value = bool(state.get("focus_active"))
    pending = state.get("pending")
    core_tools._pending_action = (pending, {"path": "report.txt"}, time.time()) if pending else None

    guard = case.get("stt", {})
    if stt_guard.is_whisper_hallucination(case["text"], guard.get("segments"), guard.get("rms", float("inf"))):
        rec.routes.append("dropped")
        return rec
    try:
        rec.reply = llm_engine.generate_response(case["text"])
    finally:
        core_tools._pending_action = None
        shared.awaiting_study_confirmation = False
    return rec


def outcome_of(rec: Recorder) -> str:
    return "dropped" if rec.routes == ["dropped"] else rec.outcome()


def matches(case: dict, rec: Recorder):
    """(ok, actual) for a case. 'none' means no tool fired and the LLM chat path
    (which may answer [IGNORE]) or a canned reply handled it."""
    actual = outcome_of(rec)
    expect = case["expect"]
    if expect == "none":
        ok = not rec.calls and actual in ("route:chat", "route:canned", "route:ignore_talk")
    else:
        ok = actual == expect
    want_args = case.get("args")
    if ok and want_args:
        got = rec.args()
        ok = all(got.get(k) == v for k, v in want_args.items())
        if not ok:
            actual = f"{actual} {json.dumps(got)}"
    return ok, actual
