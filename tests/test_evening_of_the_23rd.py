"""22:35 to 22:40. "Remind me in 10 minutes that I need to go to sleep" - "Rest well." No reminder. "Greet me man" - nothing.
"What is this?" - "I have no eyes, sir." "Stop seeing me" - "Goodbye", and he was deaf until he was started again."""
import time
from types import SimpleNamespace

import pytest

import brain_pool
import commands
import directed_speech_engine as d
import greeting_engine
import llm_engine
import shared
import voice_engine
from tools import core_tools, vision_tools


@pytest.mark.parametrize("said", ["No, no, Alfred, just remind me in 10 minutes that I need to go to sleep.", "Stop seeing me.", "stop the music", "how did I sleep last night", "I want to quit my job",
                                  "is there an exit nearby", "goodbye in French?", "what does standby mean", "stop the timer", "I can't sleep"])
def test_a_word_in_a_sentence_neither_sends_him_to_sleep_nor_ends_him(said):
    assert not commands.is_whole(said, commands.STANDBY_PHRASES) and not commands.is_whole(said, commands.EXIT_PHRASES)


@pytest.mark.parametrize("said", ["Go to sleep.", "Alfred, go to sleep now please", "Stop.", "ok bye Alfred", "That's all, thanks.", "stand down", "So jao Alfred"])
def test_sent_to_sleep(said):
    assert commands.is_whole(said, commands.STANDBY_PHRASES) and not commands.is_whole(said, commands.EXIT_PHRASES)


@pytest.mark.parametrize("said", ["Shut yourself down.", "Alfred, exit", "turn yourself off please"])
def test_told_to_leave(said):
    assert commands.is_whole(said, commands.EXIT_PHRASES)


@pytest.fixture
def house(monkeypatch):
    done = []
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(llm_engine, "_look_for", ("", 0.0))
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, args=None, *a, **k: done.append((name, args)) or "A blue pen, sir.")
    monkeypatch.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)
    monkeypatch.setattr(llm_engine, "_auto_save_memory", lambda *a: None)
    return done


def test_the_reminder_is_set(house):
    llm_engine._generate_response_unlocked("No, no, Alfred, just remind me in 10 minutes that I need to go to sleep.", None)
    assert house[0][0] == "set_dynamic_reminder" and house[0][1]["minutes"] == 10 and "sleep" in house[0][1]["topic"]


def test_what_is_this_then_the_camera(house):
    assert "shall I look through the camera?" in llm_engine._generate_response_unlocked("Can you tell me what is this?", None) and not house
    assert llm_engine._generate_response_unlocked("Use the camera lamp.", None) == "A blue pen, sir."
    assert house == [("look_through_camera", {"question": "Can you tell me what is this?"})]


def test_or_the_screen(house):
    llm_engine._generate_response_unlocked("what's this?", None)
    llm_engine._generate_response_unlocked("the screen", None)
    assert house == [("analyze_screen", {"query": "what's this?"})]


@pytest.mark.parametrize("said, looks", [("What am I holding?", True), ("look at this", True), ("how do I look", True), ("of the camera.", True), ("can you see me", True), ("use the camera and tell me what I'm holding", True),
                                         ("turn off the camera", False), ("open the camera app", False), ("which camera should I buy", False), ("look at my screen", False), ("what is this error", False),
                                         ("what is this song", False), ("I see what you mean", False), ("look at the email from Rahul", False), ("stop seeing me", False)])
def test_when_he_looks(house, said, looks):
    turn = llm_engine._Turn(said, time.time())
    llm_engine._route_look(turn)
    assert [n for n, _ in house] == (["look_through_camera"] if looks else [])


def test_a_camera_that_is_off_is_said_plainly(house, monkeypatch):
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda *a, **k: "Error: the camera isn't available. It may be covered, off, or in use by another app.")
    assert "isn't available" in llm_engine._generate_response_unlocked("what am I holding?", None)


def test_the_picture_goes_with_the_question(monkeypatch):
    import numpy as np
    import screen_copilot
    import security_engine
    sent = []
    monkeypatch.setattr(security_engine, "get_latest_frame", lambda: np.zeros((40, 60, 3), "uint8"))
    monkeypatch.setattr(screen_copilot, "_call_gemini_vision", lambda jpeg, ask, who: sent.append((jpeg[:2], ask)) or "A pen, sir.")
    assert vision_tools.look_through_camera("what is this?") == "A pen, sir." and sent[0][0] == b"\xff\xd8" and "what is this?" in sent[0][1]
    assert "look_through_camera" in core_tools.AVAILABLE_TOOLS if hasattr(core_tools, "AVAILABLE_TOOLS") else True


@pytest.mark.parametrize("said, others, since, heard", [("Greet me man.", [], 3, True), ("play something bro", [], 3, True), ("Greet me man.", ["a friend"], 3, False), ("come here man", [], 60, False), ("papa come here", [], 3, False)])
def test_man_is_him_when_they_are_talking(monkeypatch, said, others, since, heard):
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_first_command", False)
    monkeypatch.setattr(d, "presence", lambda: (True, others))
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda t: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: time.time() - since)
    assert d.is_speech_directed(said)[0] == heard


def test_he_greets_when_opened_and_when_asked(monkeypatch, tmp_path, house):
    monkeypatch.setattr(greeting_engine, "STORE", tmp_path / "g.json")
    monkeypatch.setattr(greeting_engine, "_state", {"said": [], "told": {}, "seen": time.time() - 60})
    monkeypatch.setattr(greeting_engine, "_ready", None)
    monkeypatch.setattr(greeting_engine, "_opened", True)
    first = greeting_engine.greet()
    assert len(first.split()) >= 4
    assert len(greeting_engine.greet().split()) <= 5                    # a moment later: a word
    asked = llm_engine._generate_response_unlocked("Greet me man.", None)
    assert len(asked.split()) >= 4 and asked != first


def test_work_behind_the_scenes_leaves_his_own_requests_alone(monkeypatch):
    used = []

    class Brain:
        def __init__(self, name=""):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda model, **k: used.append(model) or (_ for _ in ()).throw(RuntimeError("no")) if model == "small-lite" else used.append(model) or "ok"))
    monkeypatch.setattr(shared, "_BrainClient", Brain)
    monkeypatch.setattr(shared, "without_retries", lambda c: c)
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (Brain(), "his own"))
    monkeypatch.setattr(brain_pool, "candidates", lambda c, m: [(c, m), (c, "second"), (c, "small-lite")])
    assert brain_pool.quietly(messages=[]) == "ok" and used == ["small-lite", "second"]


@pytest.mark.parametrize("window, command, closed", [(77, ["pythonw.exe", "jarvis_app.py"], True), (77, ["chrome.exe"], False), (0, [], False)])
def test_shut_yourself_down_closes_only_his_own_window(monkeypatch, window, command, closed):
    import psutil
    from tools import pc_tools
    posted = []

    class Find:
        restype = None

        def __call__(self, *a):
            return window
    monkeypatch.setattr(pc_tools, "_user32", SimpleNamespace(FindWindowW=Find(), GetWindowThreadProcessId=lambda *a: 1, PostMessageW=lambda h, message, *a: posted.append(message) or 1))
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(cmdline=lambda: command))
    assert pc_tools.close_him() == closed and posted == ([0x0010] if closed else [])
