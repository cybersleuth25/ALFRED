"""23 December, 17:18-17:23: three to five seconds a reply, the same answer twice, and "Doomjoist" long after it was corrected."""
import asyncio
import time
from types import SimpleNamespace as NS

import pytest

import agent_brain
import brain_pool
import care_engine
import edge_voice
import llm_engine
import voice_engine

TWICE = "It may be a typo or a very niche reference.I’m not finding any specific review, sir."


def _stream(text, size=5):
    for i in range(0, len(text), size):
        yield NS(choices=[NS(delta=NS(content=text[i:i + size], tool_calls=None))])


def _client(text):
    return NS(chat=NS(completions=NS(create=lambda **kw: _stream(text))))


# ── The answer once ──

@pytest.mark.parametrize("text", ["He agreed. I did too.", "Call System.Out.println here.", "Node.js from google.com, version 2.5.",
                                  "Dr.Rao is at the U.S. office.", "Really?! Yes."])
def test_ordinary_text_is_not_cut(text):
    assert brain_pool.second_answer_at(text) == 0


@pytest.mark.parametrize("size", [1, 4, 200])
def test_the_agent_says_it_once(size):
    said = []
    speaker = agent_brain._Speaker(said.append)
    client = NS(chat=NS(completions=NS(create=lambda **kw: _stream(TWICE, size))))
    content, _ = agent_brain._call(client, "m", [], [], speaker.feed)
    speaker.flush()
    assert content == "It may be a typo or a very niche reference."
    assert " ".join(said).strip() == content


def test_the_chat_says_it_once():
    said = []
    assert llm_engine._stream_chat_reply(_client(TWICE), "m", [], said.append) == "It may be a typo or a very niche reference."
    assert "finding" not in " ".join(said)


# ── Something he doesn't know ──

@pytest.mark.parametrize("reply", ["Marvel’s “Doomsday” isn’t a film or series I’m familiar with, sir. Could you tell me more?",
                                   "I'm not aware of any review called that, sir.", "I've never heard of it, sir."])
def test_a_title_he_does_not_know_is_looked_up_and_nothing_is_said(reply):
    said = []
    assert llm_engine._stream_chat_reply(_client(reply), "m", [], said.append) == "[TOOLS]"
    assert not said


@pytest.mark.parametrize("reply", ["I'm not aware of any plans tonight, sir.", "You are not heard often, sir.", "Quite right, sir."])
def test_other_answers_stand(reply):
    assert llm_engine._stream_chat_reply(_client(reply), "m", [], lambda s: None) == reply


# ── The word he misheard ──

@pytest.fixture
def lost(monkeypatch):
    monkeypatch.setattr(llm_engine, "_last_reply_at", time.time())
    monkeypatch.setattr(llm_engine, "_conversation_history", [
        {"role": "user", "content": "What is Doomjoist review?"}, {"role": "assistant", "content": "I’m not finding any “Doomjoist review,” sir."}])


@pytest.mark.parametrize("said, meant", [("Doomsday.", "What is Doomsday review?"), ("No, I said Doomsday", "What is Doomsday review?"),
                                         ("It's Marvel's Doomsday.", "What is Marvel's Doomsday review?")])
def test_a_corrected_word_asks_the_question_again(lost, said, meant):
    assert llm_engine._corrected(said) == meant
    assert llm_engine._conversation_history == []


@pytest.mark.parametrize("said", ["Thank you.", "Nothing, just my bed.", "What about Dune?", "Leave it.", "Open YouTube"])
def test_anything_else_is_taken_as_said(lost, said):
    assert llm_engine._corrected(said) == said


def test_after_a_proper_answer_nothing_is_corrected(lost):
    llm_engine._conversation_history[-1]["content"] = "It has had good reviews, sir."
    assert llm_engine._corrected("Doomsday.") == "Doomsday."


# ── About him ──

@pytest.mark.parametrize("text, personal", [("You are just an AI.", True), ("what would you do if I just vanished now?", True), ("do you care about me", True),
                                            ("are you human", True), ("what machine learning is", False), ("are you using the AI model", False),
                                            ("you are right", False)])
def test_what_is_between_the_two_of_them(text, personal):
    assert care_engine.between_us(text) is personal


# ── The open line ──

def test_the_open_line_failing_falls_back_to_the_ordinary_way(monkeypatch, tmp_path):
    async def broken(*a, **k):
        raise ConnectionError("hung up")

    class Ordinary:
        def __init__(self, text, voice, **kw):
            pass

        async def save(self, path):
            with open(path, "wb") as f:
                f.write(b"x" * 500)
    monkeypatch.setattr(voice_engine, "WARM_LINE", True)
    monkeypatch.setattr(edge_voice, "clip", broken)
    monkeypatch.setattr(voice_engine.edge_tts, "Communicate", Ordinary)
    assert asyncio.run(voice_engine._edge_clip("Sir?", str(tmp_path / "a.mp3")))


@pytest.mark.parametrize("slow, asked", [(False, 1), (True, 2)])
def test_a_slow_opening_is_asked_for_twice_a_quick_one_once(monkeypatch, tmp_path, slow, asked):
    calls = []

    async def make(text, path):
        calls.append(path)
        await asyncio.sleep(5 if slow and len(calls) == 1 else 0.01)
        with open(path, "wb") as f:
            f.write(b"x" * 500)
        return True
    monkeypatch.setattr(voice_engine, "HEDGE_AFTER", 0.1)
    monkeypatch.setattr(voice_engine, "_edge_clip", make)
    t = time.time()
    assert asyncio.run(voice_engine._edge_clip_hedged("Sir?", str(tmp_path / "a.mp3")))
    assert len(calls) == asked and time.time() - t < 2 and [p.name for p in tmp_path.iterdir()] == ["a.mp3"]
