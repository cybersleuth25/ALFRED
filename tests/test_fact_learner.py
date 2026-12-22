"""Facts learned from conversation: only the user's own words, only lasting things, easy to undo."""
from datetime import date, timedelta

import pytest

import fact_learner
import llm_engine
import memory_engine
import shared

SAID = "I study computer science at VTU and my DBMS exam is tomorrow"
TOMORROW = (date.today() + timedelta(days=1)).isoformat()


def _propose(monkeypatch, *proposals):
    monkeypatch.setattr(fact_learner, "_ask_model", lambda text, known: list(proposals))


def _facts():
    return [f["fact"] for f in memory_engine.get_user_facts()]


@pytest.mark.parametrize("text, worth", [
    (SAID, True), ("my sister Aisha is visiting next week", True), ("mera exam agle hafte hai", True), ("मेरा exam कल है", True),
    ("what is my schedule today", False), ("play my favourite songs", False), ("Jarvis, remind me about my exam", False),
    ("the sky is blue today", False), ("thank you", False), ("how do I look", False), ("remember that I like tea", False),
])
def test_only_statements_about_themselves_cost_a_model_call(text, worth):
    assert fact_learner.worth_reading(text) is worth


def test_facts_are_saved_with_the_words_they_came_from(monkeypatch):
    _propose(monkeypatch,
             {"fact": "Studies computer science at VTU.", "quote": "I study computer science at VTU"},
             {"fact": "Has a DBMS exam.", "quote": "my DBMS exam is tomorrow", "until": TOMORROW})
    assert len(fact_learner.learn(SAID)) == 2
    first, second = memory_engine.get_user_facts()
    assert first["quote"] == "I study computer science at VTU" and first["expires_on"] is None
    assert second["expires_on"] == TOMORROW


@pytest.mark.parametrize("bad", [
    {"fact": "Works at Google as an engineer.", "quote": "I work at Google"},                  # never said
    {"fact": "Studies computer science at VTU.", "quote": ""},                                 # no evidence
    {"fact": "Has a DBMS exam.", "quote": "my DBMS exam is", "until": "2020-01-01"},           # already over
    {"fact": "Has a DBMS exam.", "quote": "my DBMS exam is", "until": "soon"},
    {"fact": "Password is hunter2.", "quote": "my DBMS exam is"},
    {"fact": "Phone number 9876543210.", "quote": "my DBMS exam is"},
    {"fact": None, "quote": None},
])
def test_unsupported_secret_or_malformed_proposals_are_refused(monkeypatch, bad):
    _propose(monkeypatch, bad)
    assert fact_learner.learn(SAID) == [] and _facts() == []


def test_date_must_match_the_day_they_named(monkeypatch):
    """The live model once saved "next Friday" as a Monday."""
    friday = date.today() + timedelta(days=(4 - date.today().weekday()) % 7 or 7)
    said = "my exam is next Friday"
    for until, saved in [(friday + timedelta(days=3), 0), (friday, 1)]:
        _propose(monkeypatch, {"fact": "Has an exam.", "quote": said, "until": until.isoformat()})
        assert len(fact_learner.learn(said)) == saved
    assert f"Friday = {friday.isoformat()}" in fact_learner._coming_days()


def test_dates_are_saved_the_way_they_are_said(monkeypatch):
    _propose(monkeypatch, {"fact": "Has a hackathon on 2099-01-09.", "quote": "a hackathon", "until": "2099-01-09"})
    assert fact_learner.learn("we have a hackathon on January 9th") == ["Has a hackathon on 9 January 2099."]


def test_duplicates_are_skipped_and_corrections_replace(monkeypatch):
    old = memory_engine.add_user_fact("Studies computer science at VTU.")
    _propose(monkeypatch, {"fact": "Studies computer science at VTU", "quote": "I study computer science at VTU"})
    assert fact_learner.learn(SAID) == []
    _propose(monkeypatch, {"fact": "Studies design at NID.", "quote": "I moved to NID", "replaces": old})
    fact_learner.learn("I moved to NID for design")
    assert _facts() == ["Studies design at NID."]
    _propose(monkeypatch, {"fact": "Has a cat named Miso.", "quote": "I have a cat", "replaces": 9999})
    fact_learner.learn("I have a cat called Miso")
    assert len(_facts()) == 2


def test_past_events_drop_off():
    memory_engine.add_user_fact("Had an exam.", expires_on=(date.today() - timedelta(days=1)).isoformat())
    memory_engine.add_user_fact("Has an exam today.", expires_on=date.today().isoformat())
    assert _facts() == ["Has an exam today."]


def test_model_failure_saves_nothing(monkeypatch):
    def down(*_):
        raise RuntimeError("429")
    monkeypatch.setattr(fact_learner, "_ask_model", down)
    assert fact_learner.learn(SAID) == []


def test_not_learned_when_off_or_when_a_guest_may_be_speaking(monkeypatch):
    started = []
    monkeypatch.setattr(fact_learner.threading, "Thread", lambda **k: type("T", (), {"start": lambda self: started.append(k["args"][0])})())
    fact_learner.learn_in_background(SAID)
    assert started == []  # conftest turns it off
    monkeypatch.setenv("ALFRED_LEARN_FACTS", "true")
    monkeypatch.setattr(fact_learner, "_others_in_room", lambda: True)
    fact_learner.learn_in_background(SAID, "voice")
    assert started == []
    fact_learner.learn_in_background(SAID, "text")
    assert started == [SAID]


def test_asking_what_he_knows(monkeypatch):
    shown = []
    monkeypatch.setattr(shared, "push_facts", lambda show=False: shown.append(show))
    assert "Nothing yet" in llm_engine.generate_response("what do you know about me?")
    for i in range(6):
        memory_engine.add_user_fact(f"Likes thing {i}.")
    reply = llm_engine.generate_response("What do you remember about me?")
    assert "likes thing 5" in reply and "likes thing 0" not in reply and "2 more" in reply
    assert shown == [True, True]


def test_forgetting_one_by_voice():
    memory_engine.add_user_fact("Studies computer science at VTU.")
    memory_engine.add_user_fact("Has a cat named Miso.")
    assert "Forgotten" in llm_engine.generate_response("forget that I study at VTU")
    assert _facts() == ["Has a cat named Miso."]
    assert fact_learner.find_fact("it") is None and fact_learner.find_fact("my dentist appointment") is None
    memory_engine.add_user_fact("Has a cat named Tofu.")
    assert fact_learner.find_fact("my cat") is None  # two fit: don't guess


def test_facts_reach_the_reply():
    memory_engine.add_user_fact("Studies computer science at VTU.")
    assert "Studies computer science at VTU." in llm_engine._chat_context_sections("hello there", "Mr. X")
