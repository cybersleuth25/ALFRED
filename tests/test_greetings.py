""""Good evening, Master Mihir. No calendar events are scheduled for today." Three times in one evening."""
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import brain_pool
import briefing_engine
import greeting_engine as g
import llm_engine
import persona_engine
import shared
import voice_engine
from tools import calendar_tools, coding_jobs, folders


@pytest.fixture(autouse=True)
def quiet_house(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "STORE", tmp_path / "greetings.json")
    monkeypatch.setattr(g, "_state", None)
    monkeypatch.setattr(g, "_ready", None)
    monkeypatch.setattr(g, "_opened", False)
    monkeypatch.setattr(llm_engine, "_last_reply_at", 0)
    monkeypatch.setattr(calendar_tools, "list_upcoming_events", lambda **k: [])
    monkeypatch.setattr(briefing_engine, "_get_weather_data", lambda: {})
    monkeypatch.setattr(coding_jobs, "_loaded", {})
    monkeypatch.setattr(folders, "projects", lambda: {})
    monkeypatch.setattr(voice_engine, "prepare", lambda text: True)
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: SimpleNamespace(name="alfred", honorific="sir", personality_prompt=""))
    monkeypatch.setattr(g, "_write", lambda *a: "")
    monkeypatch.delenv("ALFRED_WAKE_GREETING", raising=False)


def gone(hours):
    g._load()["seen"] = time.time() - hours * 3600


def topics(when, gone_hours, kind="greeting"):
    return [k.rsplit(" ", 1)[0] for k, _ in g._topics(when, (when - timedelta(hours=gone_hours)).timestamp(), kind)]


def test_a_minute_later_it_is_only_a_word_and_never_the_same_one():
    gone(0.02)
    said = [g.greet() for _ in range(12)]
    assert all(len(s.split()) <= 5 for s in said)
    assert all(s not in said[max(0, i - 4):i] for i, s in enumerate(said))


def test_after_hours_away_no_two_are_alike():
    said = []
    for _ in range(10):
        gone(3)
        g._ready = None
        g.get_ready()
        said.append(g.greet())
    assert len(set(said)) == 10 and not any("Master" in s or "scheduled" in s or "degrees" in s for s in said)


def test_nothing_is_made_while_they_wait(monkeypatch):
    monkeypatch.setattr(g, "_compose", lambda *a: pytest.fail("too late for that"))
    gone(3)
    assert g.greet().endswith((".", "?"))


def test_it_is_remembered_after_a_restart(monkeypatch):
    gone(3)
    first = g.greet()
    monkeypatch.setattr(g, "_state", None)
    assert g._load()["said"] == [first] and g.kind_for(time.time() - g._last_seen()) == "again"


def test_each_thing_is_brought_up_once(monkeypatch):
    monkeypatch.setattr(calendar_tools, "list_upcoming_events", lambda **k: [{"id": "7", "summary": "Dentist", "start": datetime.now().astimezone() + timedelta(hours=1)}])
    gone(0.5)
    g.get_ready()
    assert "dentist" in g.greet()
    gone(0.5)
    g.get_ready()
    assert "dentist" not in g.greet()


def test_what_is_on_his_mind(monkeypatch):
    assert topics(datetime(2026, 12, 24, 8, 0), 9) == ["morning"]
    assert topics(datetime(2026, 12, 24, 9, 0), 6.5)[0] == "late night"
    assert topics(datetime(2026, 12, 24, 0, 30), 3) == ["late"]
    assert topics(datetime(2026, 12, 24, 13, 30), 3) == ["lunch"]
    assert topics(datetime(2026, 12, 24, 16, 0), 2) == []
    assert topics(datetime(2026, 12, 24, 18, 0), 80) == ["away", "evening"]
    monkeypatch.setattr(briefing_engine, "_get_weather_data", lambda: {"rain_chance": 90, "description": "Cloudy"})
    assert topics(datetime(2026, 12, 24, 16, 0), 2) == ["rain"]
    assert topics(datetime(2026, 12, 24, 16, 0), 0.5, "back") == []


@pytest.mark.parametrize("line, thought", [
    ("Tea is still warm, sir.", "There you are, sir."), ("Hoping the walk did you good, sir.", "Good to hear you, sir."), ("You look rather exhausted, sir?", "Still up, sir?"),
    ("How may I assist, sir?", "How are things, sir?"), ("What's the status of Orbis, sir?", "How is Orbis coming along, sir?"), ("It is 21 outside, sir.", "Rain about, sir."), ("Took your time, sir.", "There you are, sir."),
    ("How is the app coming along, sir?", "How is Orbis coming along, sir?"), ("Rain about, sir. Going out?", "Rain about, sir.")])
def test_he_makes_nothing_up(line, thought):
    assert g._unfit(line, thought, len(thought.split()) + 3, []) or g._strays(line, thought)


def test_fresh_words_for_a_true_thought_are_welcome(monkeypatch):
    monkeypatch.undo()
    answer = json.dumps({"lines": ["How may I assist, sir?", "Is Orbis behaving, sir?"]})
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=answer))]))))
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (client, "m"))
    monkeypatch.setattr(brain_pool, "candidates", lambda c, m: [(c, m)])
    assert g._write(SimpleNamespace(honorific="sir"), "How is Orbis coming along, sir?", []) == "Is Orbis behaving, sir?"


def test_the_backup_model_answers_background_questions_too(monkeypatch):
    client = brain_pool.GeminiClient("key")
    piece = lambda t: SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=t, tool_calls=None))])
    monkeypatch.setattr(client, "_stream", lambda **k: iter([piece("Hel"), piece(None), piece("lo")]))
    assert client.chat.completions.create(model="m", messages=[]).choices[0].message.content == "Hello"


def test_and_what_about_the_other_one(monkeypatch, tmp_path):
    monkeypatch.setattr(folders, "projects", lambda: {"intazaam": tmp_path / "INTAZAAM"})
    monkeypatch.setattr(coding_jobs, "_news_at", time.time())
    assert coding_jobs.understand("And what about Intazam?") == ("project_news", {"project": "INTAZAAM"})
    assert coding_jobs.understand("what about dinner?") is None
    monkeypatch.setattr(coding_jobs, "_news_at", 0)
    assert coding_jobs.understand("And what about dinner?") is None


def test_what_a_project_without_a_readme_is(tmp_path):
    (tmp_path / "Shop").mkdir()
    (tmp_path / "Shop" / "SPEC.md").write_text("# Spec\n\n**Shop** is a small till for corner stores. It works offline.\n", encoding="utf-8")
    assert coding_jobs._purpose(tmp_path / "Shop") == "Shop is a small till for corner stores."
