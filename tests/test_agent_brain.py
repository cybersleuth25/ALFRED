import types

import pytest

import shared
import agent_brain
import llm_engine


def _chunk(content=None, tool_calls=None):
    delta = types.SimpleNamespace(content=content, tool_calls=tool_calls)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=delta)])


def _tool_chunks(name, args_json, call_id="c1"):
    """A tool call split across two stream chunks, like the real API does."""
    half = len(args_json) // 2
    first = types.SimpleNamespace(index=0, id=call_id, function=types.SimpleNamespace(name=name, arguments=args_json[:half]))
    second = types.SimpleNamespace(index=0, id=None, function=types.SimpleNamespace(name=None, arguments=args_json[half:]))
    return [_chunk(tool_calls=[first]), _chunk(tool_calls=[second])]


class FakeClient:
    """Plays back one scripted model turn per create() call and records the requests."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.chat = types.SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.requests.append(kwargs)
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return iter(turn)


PERSONA = types.SimpleNamespace(name="alfred", display_name="Alfred", honorific="sir", personality_prompt="")


@pytest.fixture
def agent(monkeypatch, mock_router_dependencies):
    calls = mock_router_dependencies["execute_tool"]
    spoken = []

    def install(turns):
        client = FakeClient(turns)
        monkeypatch.setattr(shared, "get_brain", lambda smart=False: (client, "openai/gpt-oss-120b"))
        return client

    return types.SimpleNamespace(install=install, calls=calls, spoken=spoken, tts=spoken.append)


@pytest.fixture
def mock_router_dependencies(monkeypatch):
    from unittest.mock import MagicMock
    from tools import core_tools
    m = MagicMock(return_value="Mocked tool execution successful")
    monkeypatch.setattr(core_tools, "execute_tool", m)
    return {"execute_tool": m}


def test_chains_two_tools_then_answers(agent):
    client = agent.install([
        _tool_chunks("get_calendar_events", '{"days": 7}'),
        _tool_chunks("create_calendar_event", '{"title": "Deep work", "start_time": "2999-10-16T10:00"}', "c2"),
        [_chunk("Done, sir. "), _chunk("Deep work is booked for Thursday at ten.")],
    ])
    out = agent_brain.run("block two hours for deep work this week", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    assert out["tools"] == ["get_calendar_events", "create_calendar_event"]
    assert agent.calls.call_args_list[1].args == ("create_calendar_event", {"title": "Deep work", "start_time": "2999-10-16T10:00"})
    assert out["speech"].endswith("Thursday at ten.")
    assert agent.spoken == ["Done, sir.", "Deep work is booked for Thursday at ten."]
    # Results go back to the model as proper tool messages
    tool_msgs = [m for m in client.requests[1]["messages"] if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0]["tool_call_id"] == "c1"
    assert client.requests[0]["reasoning_effort"] == agent_brain.REASONING


def test_stops_at_confirmation_gate(agent):
    agent.install([_tool_chunks("send_whatsapp", '{"contact_name": "Kabir", "message": "late"}')])
    agent.calls.return_value = "CONFIRMATION REQUIRED: I need your approval to send a WhatsApp to Kabir."
    out = agent_brain.run("tell kabir I'm late", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    assert out["speech"].startswith("I need your approval")
    assert agent.calls.call_count == 1


def test_find_tools_adds_tools_for_the_next_step(agent):
    client = agent.install([
        _tool_chunks("find_tools", '{"need": "set screen brightness"}'),
        _tool_chunks("set_brightness", '{"level": 30}', "c2"),
        [_chunk("Brightness is at thirty percent, sir.")],
    ])
    out = agent_brain.run("dim things a bit", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    offered_later = {t["function"]["name"] for t in client.requests[1]["tools"]}
    assert "set_brightness" in offered_later
    assert out["tools"] == ["set_brightness"]


def test_ignore_is_never_spoken(agent):
    agent.install([[_chunk("[IGNORE]")]])
    out = agent_brain.run("okay put that one on the left", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    assert out["speech"] == "[IGNORE]"
    assert agent.spoken == []


def test_unknown_tool_gets_an_error_not_a_crash(agent):
    agent.install([_tool_chunks("teleport", "{}"), [_chunk("I can't do that one, sir.")]])
    out = agent_brain.run("teleport me", [], PERSONA, "Master Mihir")
    assert out["tools"] == [] and "can't" in out["speech"]


def test_rate_limit_retries_on_the_fast_model(agent, monkeypatch):
    class RateLimit(Exception):
        status_code = 429

    client = agent.install([RateLimit("Rate limit reached"), [_chunk("Sunny and 31 degrees, sir.")]])
    monkeypatch.setattr(shared, "LOCAL_MODEL", "openai/gpt-oss-20b")
    out = agent_brain.run("weather?", [], PERSONA, "Master Mihir")
    assert out["speech"].startswith("Sunny")
    assert client.requests[1]["model"] == "openai/gpt-oss-20b"


def test_model_failure_returns_none_so_the_legacy_loop_runs(agent):
    agent.install([RuntimeError("boom")])
    assert agent_brain.run("weather?", [], PERSONA, "Master Mihir") is None


def test_tool_index_picks_relevant_tools():
    names = agent_brain.TOOLS.search("set brightness to 40", 10)
    assert "set_brightness" in names


def test_schemas_mark_required_params():
    s = agent_brain.TOOLS.schemas["set_brightness"]["function"]["parameters"]
    assert "level" in s["properties"] and "level" in s["required"]


def test_dangerous_tools_are_not_offered():
    assert not agent_brain.EXCLUDED_TOOLS & set(agent_brain.TOOLS.schemas)


# ── llm_engine wiring ──

def test_chat_path_hands_over_to_the_agent_on_tools_marker(monkeypatch):
    seen = []
    monkeypatch.setattr(llm_engine, "_stream_chat_reply", lambda *a, **k: "[TOOLS]")
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: seen.append(turn.prompt) or "Agent handled it.")
    llm_engine._conversation_history.clear()
    reply = llm_engine.generate_response("what do you reckon bitcoin is at")
    assert reply == "Agent handled it." and seen == ["what do you reckon bitcoin is at"]
    assert llm_engine._conversation_history == []  # the chat path's user turn was taken back


def test_legacy_mode_switch(monkeypatch):
    monkeypatch.setenv("ALFRED_AGENT_MODE", "legacy")
    assert not llm_engine._native_agent_enabled()
    monkeypatch.setenv("ALFRED_AGENT_MODE", "native")
    assert llm_engine._native_agent_enabled()


def test_stray_ignore_after_acting_is_dropped(agent):
    agent.install([_tool_chunks("keyboard_type", '{"text": "hello world"}'), [_chunk("Typed it, sir. [IGNORE]")]])
    out = agent_brain.run("type hello world", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    assert out["speech"] == "Typed it, sir."
    assert agent.spoken == ["Typed it, sir."]


@pytest.mark.parametrize("text,multi", [
    ("find a free two hour slot this week and block it for deep work", True),
    ("check the weather in pune and if it's going to rain remind me at 3", True),
    ("check how reliance is trading and send that to kabir on whatsapp", True),
    ("search for black holes and then summarize it", True),
    ("open notepad and play believer", False),           # the fast path splits this one itself
    ("my brain is fried after that exam", False),
    ("i was playing football and then we went home", False),
    ("remind me to call mom at 6", False),
    ("play some lofi", False),
])
def test_multi_step_detection(text, multi):
    assert llm_engine._is_multi_step(text) is multi


def test_waits_briefly_when_both_models_are_rate_limited(agent, monkeypatch):
    class RateLimit(Exception):
        status_code = 429

    msg = "Rate limit reached ... Please try again in 1.5s. Need more tokens?"
    client = agent.install([RateLimit(msg), RateLimit(msg), [_chunk("Committed, sir.")]])
    monkeypatch.setattr(shared, "LOCAL_MODEL", "openai/gpt-oss-20b")
    slept = []
    monkeypatch.setattr(agent_brain.time, "sleep", slept.append)
    out = agent_brain.run("commit my changes", [], PERSONA, "Master Mihir", tts_callback=agent.tts)
    assert out["speech"] == "Committed, sir."
    assert slept and 1.5 <= slept[0] <= 2.0
    assert agent.spoken[0] == "One moment, sir."


@pytest.mark.parametrize("text,secs", [("try again in 4.2s", 4.2), ("try again in 350ms", 0.35), ("try again in 1m2.5s", 62.5), ("nope", None)])
def test_retry_after_parsing(text, secs):
    got = agent_brain._retry_after(Exception(text))
    assert (got is None and secs is None) or abs(got - secs) < 1e-6


def test_repeated_identical_call_is_not_executed_twice(agent):
    send = _tool_chunks("keyboard_type", '{"text": "hello"}')
    agent.install([send, _tool_chunks("keyboard_type", '{"text": "hello"}', "c2"), [_chunk("Typed it, sir.")]])
    out = agent_brain.run("type hello", [], PERSONA, "Master Mihir")
    assert agent.calls.call_count == 1 and out["tools"] == ["keyboard_type"]


def test_nothing_runs_behind_a_pending_confirmation(agent):
    gated = types.SimpleNamespace(index=0, id="c1", function=types.SimpleNamespace(
        name="send_whatsapp", arguments='{"contact_name": "Kabir", "message": "late"}'))
    after = types.SimpleNamespace(index=1, id="c2", function=types.SimpleNamespace(
        name="keyboard_type", arguments='{"text": "sent"}'))
    agent.install([[_chunk(tool_calls=[gated, after])]])
    agent.calls.return_value = "CONFIRMATION REQUIRED: I need your approval to send a WhatsApp to Kabir."
    out = agent_brain.run("tell kabir I'm late and type sent", [], PERSONA, "Master Mihir")
    assert agent.calls.call_count == 1 and out["tools"] == ["send_whatsapp"]


def test_wrap_up_after_the_last_step_sends_no_tools(agent, monkeypatch):
    monkeypatch.setattr(agent_brain, "MAX_STEPS", 2)
    client = agent.install([
        _tool_chunks("keyboard_type", '{"text": "a"}'),
        _tool_chunks("keyboard_type", '{"text": "b"}', "c2"),
        [_chunk("I typed both, sir.")],
    ])
    out = agent_brain.run("type a then type b then more", [], PERSONA, "Master Mihir")
    assert out["speech"] == "I typed both, sir."
    assert "tools" not in client.requests[-1] and "tool_choice" not in client.requests[-1]


def test_long_history_never_pushes_the_request_out_of_the_tool_query(agent, monkeypatch):
    seen = []
    monkeypatch.setattr(agent_brain, "select_tools", lambda q: seen.append(q) or ["search_web"])
    agent.install([[_chunk("Done, sir.")]])
    history = [{"role": "user", "content": "x" * 900}, {"role": "assistant", "content": "ok"}]
    agent_brain.run("set brightness to 40", history, PERSONA, "Master Mihir")
    assert seen[0].endswith("set brightness to 40")


def test_calendar_events_in_the_past_are_refused():
    assert "in the past" in agent_brain._refuse_past_event("create_calendar_event", {"start_time": "2020-01-01T10:00:00"})
    assert agent_brain._refuse_past_event("create_calendar_event", {"start_time": "2999-01-01T10:00:00"}) is None
    assert agent_brain._refuse_past_event("create_calendar_event", {"start_time": "tomorrow at 5pm"}) is None
    assert agent_brain._refuse_past_event("add_reminder", {"start_time": "2020-01-01T10:00:00"}) is None


def test_clause_tools_are_offered_for_two_part_requests():
    names = agent_brain.select_tools("check the weather in pune and if it rains remind me at 3 to carry an umbrella")
    assert "check_weather" in names and any("remind" in n for n in names)


def test_conditional_request_waits_for_the_first_result(agent):
    both = _tool_chunks("check_weather", '{"city": "Pune"}') + [
        _chunk(tool_calls=[types.SimpleNamespace(index=1, id="c2", function=types.SimpleNamespace(name="add_reminder", arguments='{"task": "umbrella"}'))])
    ]
    client = agent.install([both, [_chunk("It's sunny in Pune, so no reminder was needed, sir.")]])
    agent.calls.return_value = "Pune: Sunny, +30 C"
    out = agent_brain.run("check the weather in pune and if it rains remind me to carry an umbrella", [], PERSONA, "Master Mihir", must_act=True)
    assert out["tools"] == ["check_weather"]          # the reminder was held back
    held = [m for m in client.requests[1]["messages"] if m["role"] == "tool" and "Not run yet" in str(m["content"])]
    assert len(held) == 1


def test_parroted_check_falls_back_to_the_draft(agent):
    agent.install([
        _tool_chunks("get_calendar_events", '{"days": 1}'),
        [_chunk("You're free tomorrow, sir.")],
        [_chunk("Check that draft before it is spoken. 1) Every action...")],
    ])
    out = agent_brain.run("look at tomorrow and then tell me", [], PERSONA, "Master Mihir", tts_callback=agent.tts, must_act=True)
    assert out["speech"] == "You're free tomorrow, sir."
    assert agent.spoken == ["You're free tomorrow, sir."]


def test_approval_request_is_spoken_even_while_the_draft_is_held(agent):
    agent.install([_tool_chunks("send_whatsapp", '{"contact_name": "Kabir", "message": "late"}')])
    agent.calls.return_value = "CONFIRMATION REQUIRED: I need your approval to send a WhatsApp to Kabir."
    agent_brain.run("check the time and send it to kabir", [], PERSONA, "Master Mihir", tts_callback=agent.tts, must_act=True)
    assert agent.spoken and agent.spoken[-1].startswith("I need your approval")


def test_must_act_keeps_requiring_a_tool_until_one_has_run(agent):
    client = agent.install([
        _tool_chunks("find_tools", '{"need": "calendar"}'),
        _tool_chunks("find_focus_slots", '{"min_minutes": 120}', "c2"),
        [_chunk("Tomorrow nine to eleven is free, sir.")],
        [_chunk("Tomorrow nine to eleven is free, sir.")],
    ])
    agent_brain.run("find a free slot and block it", [], PERSONA, "Master Mihir", must_act=True)
    assert [r.get("tool_choice") for r in client.requests[:3]] == ["required", "required", "auto"]


# ── Nothing goes on the calendar that wasn't asked for ──

_EVENT = '{"title": "Printer issue", "start_time": "2999-12-24T18:45:00"}'


@pytest.mark.parametrize("said", ["to my calendar", "No, I said sign into my calendar."])
def test_an_event_nobody_asked_for_is_not_created(agent, said):
    client = agent.install([_tool_chunks("create_calendar_event", _EVENT), [_chunk("What about your calendar, sir?")]])
    agent_brain.run(said, [{"role": "user", "content": "add the viva to my calendar"}, {"role": "assistant", "content": "Done, sir."}], PERSONA, "sir")
    assert not agent.calls.called
    assert "didn't ask" in str(client.requests[1]["messages"][-1]["content"])


@pytest.mark.parametrize("said, before", [
    ("schedule a viva for Monday at ten", []),
    ("block two hours for study tonight", []),
    ("kal paanch baje meeting daal do", []),
    ("yes please", [{"role": "user", "content": "my viva is on Monday"}, {"role": "assistant", "content": "Shall I put it in your calendar, sir?"}]),
    ("five o'clock", [{"role": "user", "content": "schedule a viva"}, {"role": "assistant", "content": "At what time, sir?"}]),
])
def test_an_event_that_was_asked_for_is_created(said, before):
    assert agent_brain.wants_event(said, before)


def test_a_yes_to_some_other_question_adds_nothing():
    assert not agent_brain.wants_event("yes", [{"role": "user", "content": "what's the weather"}, {"role": "assistant", "content": "Rain, sir. Anything else?"}])
