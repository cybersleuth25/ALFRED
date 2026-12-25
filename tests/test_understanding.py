"""Moments from 22 and 23 December when he seemed dumb, kept as tests."""
import time
from types import SimpleNamespace

import pytest

import agent_brain
import context_engine
import llm_engine
import persona_engine
import shared
import stt_engine
import stt_guard


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_last_reply_at", 0.0)
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(shared, "said_to_him", False)
    monkeypatch.setattr(shared, "heard_otherwise", [])


def _brain(monkeypatch, answer):
    asked = []

    def create(**kw):
        asked.append(kw)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (client, "m"))
    return asked


# ── What was said ──

@pytest.mark.parametrize("first, second, answer, said", [
    ("Any news on chicken manure?", "any news on Chikkamagaluru", "Any news on Chikkamagaluru?", "Any news on Chikkamagaluru?"),
    ("open the door", "open the store", "Sure! Here is a poem about elephants and tigers.", "open the door"),
    ("open the door", "open the store", RuntimeError("down"), "open the door"),
])
def test_two_readings_become_one(monkeypatch, first, second, answer, said):
    _brain(monkeypatch, answer)
    shared.heard_otherwise = [second]
    assert llm_engine._what_was_said(first) == said
    assert shared.heard_otherwise == []


def test_a_sure_reading_costs_nothing(monkeypatch):
    asked = _brain(monkeypatch, "x")
    assert llm_engine._what_was_said("open my notes") == "open my notes" and not asked


@pytest.mark.parametrize("said, rest", [
    ("Alfred feels dumb, to be frank.", "Alfred feels dumb, to be frank."),
    ("Jarvis is really slow today", "Jarvis is really slow today"),
    ("Alfred, is it raining?", "is it raining?"),
    ("Alfred is it raining", "is it raining"),
    ("Alfred, what is this", "what is this"),
])
def test_said_about_him_keeps_his_name(said, rest):
    assert stt_engine.after_name(said) == rest
    assert persona_engine.check_direct_address(said)[1] == rest


def test_names_from_his_last_reply_are_expected_next():
    prompt = stt_guard.whisper_prompt("The latest, sir: Sunil offers prayers at Bababudangiri today.")
    assert "Bababudangiri" in prompt and "latest" not in prompt
    assert stt_guard.only_repeats("Mudigere, Hassan.", ["Mudigere", "Hassan"])
    assert not stt_guard.only_repeats("weather in Mudigere", ["Mudigere", "Hassan"])


# ── What it is about ──

def _turn(text):
    return llm_engine._Turn(text, time.time())


def _after_the_headline(monkeypatch):
    monkeypatch.setattr(llm_engine, "_last_reply_at", time.time())
    monkeypatch.setattr(llm_engine, "_conversation_history", [
        {"role": "user", "content": "any news"},
        {"role": "assistant", "content": "Earthquake: Magnitude 4.0 quake hits Dakshina Kannada and Hassan."}])


def test_a_question_about_the_headline_is_not_a_new_request(monkeypatch):
    _after_the_headline(monkeypatch)
    sent = []
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: sent.append(turn) or "answer")
    assert llm_engine._route_tool_shortcut(_turn("So what earthquake? Was it huge?")) == "answer"
    # Not must_act: forced to use a tool it saw no need for, the model errored, and he said "I encountered an error"
    assert sent[0].about_last and not getattr(sent[0], "must_act", False)
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: "explained")
    assert llm_engine._route_tool_shortcut(_turn("Why did the earthquake happen?")) == "explained"


def test_the_same_words_out_of_the_blue_still_use_the_shortcut(monkeypatch):
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, kw: f"ran {name}")
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: pytest.fail("not a follow-up"))
    assert llm_engine._route_tool_shortcut(_turn("any earthquakes")) == "ran get_earthquakes"
    _after_the_headline(monkeypatch)
    assert llm_engine._route_tool_shortcut(_turn("show me earthquakes")) == "ran get_earthquakes"


def test_a_table_is_told_not_read_out(monkeypatch):
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, kw: "Report:\n- 4.5 Bhutan\n- 4.9 Kabul")
    monkeypatch.setattr(llm_engine, "chat", lambda **kw: {"message": {"content": "[MOOD: calm] Nothing near you, sir."}})
    assert llm_engine._route_tool_shortcut(_turn("any earthquakes")) == "Nothing near you, sir."


@pytest.mark.parametrize("text, tool", [
    ("i'm feeling so cold", None), ("my health is not good", None), ("any updates", None),
    ("what's going on with my laptop", None), ("i want a cold coffee", None),
    ("is it cold outside", "check_weather"), ("what's going on in the world", "get_news"),
    ("district health score", "generate_district_health_score"), ("how hot is it today", "check_weather"),
])
def test_a_word_alone_does_not_make_it_a_command(text, tool):
    assert llm_engine._detect_tool_shortcut(text) == tool


# ── Being answered ──

@pytest.mark.parametrize("for_him", [True, False])
def test_called_by_name_he_never_just_stays_silent(monkeypatch, for_him):
    monkeypatch.setattr(llm_engine, "_turn_source", "voice")
    monkeypatch.setattr(shared, "said_to_him", for_him)
    monkeypatch.setattr(llm_engine, "_chat_with_fallback", lambda *a, **k: "[IGNORE]")
    heard = []
    reply = llm_engine._chat_path(llm_engine._Turn("the mass general to", time.time(), heard.append))
    assert ("catch that" in reply) is for_him
    assert heard == [reply]
    assert llm_engine._conversation_history == []


def test_an_option_that_does_not_exist_is_dropped(monkeypatch):
    from tools import core_tools
    ran = []
    monkeypatch.setattr(core_tools, "execute_tool", lambda name, args: ran.append(args) or "ok")
    monkeypatch.setitem(agent_brain.TOOLS.schemas, "get_news", {"function": {"parameters": {"properties": {"topic": {}}}}})
    job = agent_brain._Job("news", [], [], SimpleNamespace(honorific="sir"), None, "m", False, False)
    call = {"function": {"name": "get_news", "arguments": '{"topic": "local", "section": "science"}'}}
    job._use(call, 0, SimpleNamespace(spoken=True, say=lambda t: None), False)
    assert ran == [{"topic": "local"}]


def test_site_names_are_not_headlines():
    items = [{"title": t, "age": ""} for t in ("Mangalore Today", "Two men held with deer antlers", "Rain expected across the hills")]
    assert "Mangalore Today" not in llm_engine._spoken_news("Hassan", items, SimpleNamespace(honorific="sir"))


# ── Leaving him in peace ──

@pytest.fixture
def quiet(monkeypatch):
    said = []
    monkeypatch.setattr(context_engine, "_last_remark", {})
    monkeypatch.setattr(context_engine, "_last_intervention_time", 0)
    monkeypatch.setattr(shared, "context_current_activity", "coding")
    monkeypatch.setattr(shared, "alfred_halted", False, raising=False)
    monkeypatch.setattr(context_engine, "_safe_speak", said.append)
    return said


def test_the_same_reminder_is_not_repeated_every_five_minutes(quiet, monkeypatch):
    start = time.time()
    for minute in range(0, 240, 5):
        now = start + 60 * minute
        monkeypatch.setattr(context_engine.time, "time", lambda now=now: now)
        if context_engine._due("break", now):
            context_engine._remark("break", "take a break", now)
    assert len(quiet) == 3          # it was 48


@pytest.mark.parametrize("idle, working", [(10, True), (900, False), (None, True)])
def test_an_empty_chair_is_not_told_to_rest(monkeypatch, idle, working):
    monkeypatch.setattr(context_engine, "_input_idle_seconds", lambda: idle)
    assert context_engine.is_user_working() is working
