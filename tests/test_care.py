"""Alfred as a person: 23 December, "I did feel the earthquake" got a report, "won't you ask how I am" got nothing."""
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import agent_brain
import brain_pool
import care_engine
import context_engine
import directed_speech_engine
import llm_engine
import persona_engine
import shared
import stt_engine
import voice_engine


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_last_reply_at", 0.0)
    monkeypatch.setattr(llm_engine, "_personal_at", 0.0)
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(voice_engine, "_mood", "")


@pytest.mark.parametrize("text", [
    "Yeah, I did feel the earthquake.", "Yeah, as I said, I felt it.", "I said won't you ask how I am.", "I'm fine, just a bit tired.",
    "I failed my exam today", "I got selected for the internship!", "I skipped lunch again", "mujhe bukhar hai yaar", "my head hurts",
    "I have a terrible headache", "you never ask how I am", "I couldn't sleep last night", "Won't you ask how I am?"])
def test_remarks_about_themselves(text):
    assert care_engine.about_them(text)


@pytest.mark.parametrize("text", [
    "any news on Chikkamagaluru", "play something sad", "I feel like listening to some music", "I'm studying now", "I am going to work",
    "remind me I have a headache tablet at nine", "what do I do, I'm tired", "open my notes", "I need the report", "how are you", "is it cold outside",
    "I have a meeting tomorrow", "we should clean it on Friday"])
def test_requests_and_small_talk_are_not(text):
    assert not care_engine.about_them(text)


def test_he_answers_the_person_not_the_topic(monkeypatch):
    monkeypatch.setattr(llm_engine, "_last_reply_at", time.time())
    monkeypatch.setattr(llm_engine, "_conversation_history", [{"role": "assistant", "content": "Earthquake: Magnitude 4.0 quake hits Hassan."}])
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: pytest.fail("looked it up"))
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: "Good grief, sir.")
    turn = lambda t: llm_engine._Turn(t, time.time())  # noqa: E731
    assert llm_engine._route_one(turn("Yeah, I did feel the earthquake.")) == "Good grief, sir."
    monkeypatch.setattr(llm_engine, "_personal_at", time.time())
    assert llm_engine._route_one(turn("Didn't sleep much, exam tension")) == "Good grief, sir."


@pytest.mark.parametrize("command", ["lock my pc", "brief me", "take a screenshot", "any earthquakes recently", "I'm tired, lock my pc", "koi gaana bajao"])
def test_a_command_is_a_command_even_in_the_middle_of_a_heart_to_heart(monkeypatch, command):
    monkeypatch.setattr(llm_engine, "_personal_at", time.time())
    monkeypatch.setattr(llm_engine, "_ROUTING_STAGES", [lambda turn: "done"])
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: pytest.fail("chatted about it"))
    assert llm_engine._route_one(llm_engine._Turn(command, time.time())) == "done"


@pytest.mark.parametrize("text, goes_on", [("volume up", False), ("shut down my computer", False), ("remember that her birthday is on june 3rd", False),
                                           ("write a song for me", False), ("got nervous and blanked out", True), ("Didn't sleep much, exam tension", True)])
def test_what_carries_a_heart_to_heart_on(monkeypatch, text, goes_on):
    monkeypatch.setattr(llm_engine, "_personal_at", time.time())
    assert llm_engine._in_a_heart_to_heart(text) is goes_on


def test_the_warmer_model_only_for_personal_things(monkeypatch):
    monkeypatch.setattr(llm_engine, "HEART_MODEL", "heart")
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: ("c", "quick"))
    monkeypatch.setattr(brain_pool, "candidates", lambda c, m: [(c, m), ("g", "heart")])
    assert llm_engine._who_answers("what's 15 percent of 2400")[1] == "quick"
    assert llm_engine._who_answers("I failed my exam")[1] == "heart"
    assert llm_engine._who_answers("got nervous and blanked out")[1] == "heart"
    assert llm_engine._who_answers("what's 15 percent of 2400")[1] == "quick"
    monkeypatch.setattr(brain_pool, "candidates", lambda c, m: [(c, m)])        # resting, or no key
    assert llm_engine._who_answers("I failed my exam")[1] == "quick"


@pytest.mark.parametrize("text, for_him", [("I said won't you ask how I am.", True), ("I'm so tired", True), ("you got that wrong", True),
                                           ("we should refactor the parser and then ship the build", False)])
def test_alone_with_him_it_is_meant_for_him(monkeypatch, text, for_him):
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_first_command", False)
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, []))
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda t: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: time.time() - 25)
    assert directed_speech_engine.is_speech_directed(text)[0] is for_him


# ── A quake at home comes first ──

def _news(*titles):
    return llm_engine._spoken_news("Chikkamagaluru", [{"title": t, "age": "7 hours ago"} for t in titles], SimpleNamespace(honorific="sir"))


def test_danger_near_home_is_said_first_and_once(monkeypatch):
    monkeypatch.setenv("USER_CITY", "Chikkamagaluru")
    titles = ("Two men held with 27 deer antlers", "Minister offers prayers at the temple", "Magnitude 4.0 quake hits Chikkamagaluru and Hassan")
    said = _news(*titles)
    assert said.index("quake") < said.index("antlers") and "all right" in said
    llm_engine._conversation_history.append({"role": "assistant", "content": said})
    assert "all right" not in _news(*titles)


# ── Asking after it later ──

def _model_says(monkeypatch, **note):
    create = lambda **kw: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(note)))])  # noqa: E731
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), "m"))


def test_he_asks_after_it_once_when_the_time_has_come(monkeypatch):
    now = datetime(2026, 12, 23, 13, 0)
    _model_says(monkeypatch, ask=True, line="How is the headache now, sir?", ask_at="2026-12-23 17:00")
    care_engine._note("I have a terrible headache", now)
    assert "terrible headache" in care_engine.lately(now)
    assert care_engine.ask_after(now + timedelta(hours=1)) == ""
    assert care_engine.ask_after(now + timedelta(hours=5)) == "How is the headache now, sir?"
    assert care_engine.ask_after(now + timedelta(hours=6)) == ""


def test_stale_or_odd_notes_are_never_spoken(monkeypatch):
    now = datetime(2026, 12, 23, 13, 0)
    for note in ({"ask": False, "line": "How is it, sir?", "ask_at": "2026-12-23 17:00"}, {"ask": True, "line": "Take care.", "ask_at": "2026-12-23 17:00"},
                 {"ask": True, "line": "How is it, sir?", "ask_at": "2027-01-30 13:00"}):
        _model_says(monkeypatch, **note)
        care_engine._note("I'm tired", now)
    assert care_engine.ask_after(now + timedelta(hours=20)) == ""
    _model_says(monkeypatch, ask=True, line="How is the headache now, sir?", ask_at="2026-12-23 17:00")
    care_engine._note("I have a headache", now)
    assert care_engine.ask_after(now + timedelta(days=6)) == ""
    assert care_engine.lately(now + timedelta(days=6)) == ""


def test_never_how_did_it_go_before_it_has_been(monkeypatch):
    now = datetime(2026, 12, 23, 17, 0)
    _model_says(monkeypatch, ask=True, line="How did the exam go, sir?", ask_at="2026-12-23 18:00")
    care_engine._note("I have my operating systems exam tomorrow morning", now)
    assert care_engine.ask_after(now + timedelta(hours=3)) == ""
    assert care_engine.ask_after(datetime(2026, 12, 24, 13, 30)) == "How did the exam go, sir?"


# ── Being Alfred ──

def test_called_by_another_name_he_is_alfred_again_afterwards(monkeypatch, tmp_path):
    monkeypatch.setattr(persona_engine, "_ACTIVE_PERSONA_FILE", str(tmp_path / "p.txt"))
    monkeypatch.setattr(persona_engine, "_home", None)
    persona_engine.switch_persona("alfred")
    persona_engine.switch_persona("friday", for_now=True)
    assert persona_engine.get_active_persona().name == "friday" and (tmp_path / "p.txt").read_text() == "alfred"
    persona_engine.go_home()
    assert persona_engine.get_active_persona().name == "alfred"
    persona_engine.switch_persona("jarvis")         # asked for: he stays
    persona_engine.go_home()
    assert persona_engine.get_active_persona().name == "jarvis"
    persona_engine.switch_persona("alfred")


@pytest.mark.parametrize("said, name", [("I need a Jarvis but a butler form. You know, Alfred.", "alfred"), ("Hey Jarvis, like Alfred would", "jarvis")])
def test_which_of_his_names_was_called(said, name):
    assert stt_engine._find_name(said).group(0).lower() .endswith(name)
    assert stt_engine.after_name("I need a Jarvis") is None


def test_his_voice_follows_the_mood(monkeypatch):
    monkeypatch.setattr(voice_engine, "RATE", "-4%")
    monkeypatch.setattr(voice_engine, "PITCH", "-5Hz")
    assert voice_engine._prosody() == {"rate": "-4%", "pitch": "-5Hz"}
    voice_engine.set_mood("sad")
    assert voice_engine._prosody() == {"rate": "-11%", "pitch": "-9Hz"}


def test_no_tool_needed_after_all_is_not_an_error(monkeypatch):
    asked = []

    def call(client, model, messages, tools, on_text, choice="auto", effort=""):
        asked.append(choice)
        if choice == "required":
            raise RuntimeError("Tool choice is required, but model did not call a tool")
        on_text("Shifting rock, sir.")
        return "Shifting rock, sir.", []
    monkeypatch.setattr(agent_brain, "_call", call)
    job = agent_brain._Job("why did it happen", [], [], SimpleNamespace(honorific="sir"), None, "m", True, False)
    assert "Shifting rock" in job.work(None)["speech"]
    assert asked[:2] == ["required", "auto"]
