"""22:20. "Can you raise the voice to 50?" - "Increasing the volume to fifty, sir." It stayed where it was."""
import time
from types import SimpleNamespace

import pytest

import brain_pool
import llm_engine
import shared
from tools import system_tools


@pytest.fixture
def room(monkeypatch):
    done = []
    monkeypatch.setattr(system_tools, "get_volume", lambda: 40)
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_last_reply_at", time.time())
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, args, *a, **k: done.append((name, args)) or f"System volume set to {args.get('level')}%.")
    monkeypatch.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)
    monkeypatch.setattr(llm_engine, "_auto_save_memory", lambda *a: None)
    return done


@pytest.mark.parametrize("said, level", [
    ("Can you raise the voice to 50?", 50), ("set the volume to 30%", 30), ("volume 70", 70), ("Alfred, turn up the volume", 55), ("turn the volume down a bit", 25),
    ("increase the volume by 20", 60), ("speak louder please", 55), ("make it quieter", 25), ("volume to full", 100), ("lower your voice", 25), ("I said raise the volume to 50", 50)])
def test_the_volume_is_really_changed(room, said, level):
    assert llm_engine._generate_response_unlocked(said, None).startswith(f"Volume's at {level}")
    assert room == [("set_volume", {"level": level})]


@pytest.mark.parametrize("said", ["what is the volume of a sphere", "turn it up", "change your voice to something else", "the sound of music", "play believer and set the volume to 40", "keep it down to earth",
                                  "how loud is a jet", "be quick", "make it 50", "put it down"])
def test_other_things_are_not_the_volume(room, said):
    assert llm_engine._volume_asked(said) is None


def test_told_it_was_not_done_he_does_it(room):
    llm_engine._conversation_history += [{"role": "user", "content": "Can you raise the voice to 50?"}, {"role": "assistant", "content": "Increasing the volume to fifty, sir."}]
    assert "sorry" in llm_engine._generate_response_unlocked("Alfred, you didn't raise the volume.", None)
    assert room == [("set_volume", {"level": 50})]


def test_told_so_about_anything_else_the_agent_acts(room, monkeypatch):
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: f"acted {turn.must_act}")
    llm_engine._conversation_history += [{"role": "user", "content": "open notepad"}, {"role": "assistant", "content": "Opening it, sir."}]
    assert llm_engine._generate_response_unlocked("you didn't open it", None) == "acted True"


@pytest.mark.parametrize("line, claim", [
    ("Increasing the volume to fifty, sir.", True), ("Certainly, sir. I'm opening the calendar now.", True), ("I've set the alarm, sir.", True), ("Of course, sir. Turning off the lights.", True),
    ("Opening the bowling is a hard job, sir.", False), ("Good evening, sir.", False), ("Setting is everything in a novel, sir.", False), ("I'm glad to hear it, sir.", False), ("The volume is at forty, sir.", False)])
def test_a_claim_without_hands_goes_to_the_hands(line, claim):
    assert bool(llm_engine._RE_CLAIMS_TO_ACT.match(line)) == claim


def test_when_one_model_is_used_up_the_next_answers(monkeypatch):
    tried = []

    def answer(client, name, messages, tts):
        tried.append(name)
        if name != "third":
            raise RuntimeError("Rate limit reached: Limit 100, Used 100. Please try again in 14m2s")
        return "Yes, sir."
    monkeypatch.setattr(brain_pool, "_resting", {})
    monkeypatch.setattr(llm_engine, "_stream_chat_reply", answer)
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (None, "best" if smart else "second"))
    monkeypatch.setattr(brain_pool, "candidates", lambda c, m: [(None, m), (None, "third")])
    assert llm_engine._chat_with_fallback(None, "best", [], None, []) == "Yes, sir." and tried == ["best", "second", "third"]
    tried.clear()
    assert llm_engine._chat_with_fallback(None, "best", [], None, []) == "Yes, sir." and tried == ["third"]       # not asked again for a quarter of an hour


def test_the_volume_control_is_found_in_old_and_new_libraries(monkeypatch):
    import pycaw.pycaw as p
    control = SimpleNamespace(GetMasterVolumeLevelScalar=lambda: 0.42)
    monkeypatch.setattr(p.AudioUtilities, "GetSpeakers", staticmethod(lambda: SimpleNamespace(EndpointVolume=control)))
    assert system_tools.get_volume() == 42
