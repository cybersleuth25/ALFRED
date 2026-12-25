"""The waits between your last word and his first (25 December 2026: 3.5 s typical, now overlapped where possible)."""
import asyncio
import queue
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

import agent_brain
import alfred
import edge_voice
import player
import speech_detector as sd
import stt_engine as stt
import voice_engine

RATE = 24000


# ── The player ──

class Loudspeaker:
    """Notes what it is given, and has played it at once."""
    made = []

    def __init__(self, rate):
        self.got, self.closed, self.log = [], False, []
        Loudspeaker.made.append(self)

    def write(self, pcm): self.got.append(pcm)
    def pause(self): self.log.append("pause")
    def resume(self): self.log.append("resume")
    def finished(self): return True
    def close(self): self.closed = True


def _play(clip, stop=None, pause=None, **options):
    Loudspeaker.made.clear()
    starts = []
    asyncio.run(player.play(clip, stop or threading.Event(), pause or threading.Event(), starts.append, loudspeaker=Loudspeaker, **options))
    return starts, Loudspeaker.made


@pytest.fixture
def clip(tmp_path):
    """0.2 s of silence, 1 s of sound, 0.9 s of silence: what Edge sends."""
    import soundfile as sf
    path = str(tmp_path / "clip.wav")
    sf.write(path, np.concatenate([np.zeros(4800), np.full(RATE, 0.3), np.zeros(21600)]), RATE)
    return path


def test_he_has_finished_when_his_voice_has(clip):
    starts, (out,) = _play(clip)
    assert starts == [0] and out.closed
    assert sum(map(len, out.got)) / RATE == pytest.approx(1.2 + player.AFTER_LAST_SOUND, abs=0.01)


def test_the_first_sentence_starts_with_its_first_sound(clip):
    (skipped,), (out,) = _play(clip, straight_away=True)
    assert skipped == pytest.approx(0.2 - player.BEFORE_FIRST_SOUND, abs=0.01)
    assert abs(out.got[0][round(0.05 * RATE)]) > 0.2


def test_he_starts_before_all_of_it_is_there(monkeypatch):
    whole = np.full(2 * RATE, 0.3, np.float32)
    monkeypatch.setattr(player, "_decode", lambda clip: (whole[:len(clip.data)], RATE))
    clip = player.Arriving("x.mp3")
    begun_with = []

    async def run():
        async def receive():
            for _ in range(4):
                await asyncio.sleep(0.05)
                clip.data += bytes(RATE // 2)
            clip.done = True
        Loudspeaker.made.clear()
        await asyncio.gather(receive(), player.play(clip, threading.Event(), threading.Event(),
                                                    lambda _: begun_with.append(len(clip.data)), loudspeaker=Loudspeaker))
    asyncio.run(run())
    assert begun_with[0] < 2 * RATE
    assert np.array_equal(np.concatenate(Loudspeaker.made[0].got), whole)       # every sample once, in order


def test_stop_silences_him_at_once(clip):
    stop = threading.Event()
    stop.set()
    assert _play(clip, stop=stop) == ([], [])


def test_silence_or_nothing_does_not_hang(monkeypatch):
    clip = player.Arriving("x.mp3")
    clip.done = True
    monkeypatch.setattr(player, "_decode", lambda clip: (np.zeros(RATE, np.float32), RATE))
    assert _play(clip) == ([], [])


# ── The opening clip ──

def _opening(monkeypatch, tmp_path, service):
    async def plain(text, path):
        open(path, "wb").write(b"whole")
        return True
    monkeypatch.setattr(edge_voice, "clip", service)
    monkeypatch.setattr(voice_engine, "STREAM_HEDGE_AFTER", 0.05)
    monkeypatch.setattr(voice_engine, "_edge_clip", plain)
    emitted, path = [], str(tmp_path / "000.mp3")

    async def emit(clip): emitted.append((clip, bytes(clip.data)))
    return asyncio.run(voice_engine._edge_opening("Good evening.", path, emit)), emitted, path


def test_the_opening_is_handed_over_at_its_first_sound(monkeypatch, tmp_path):
    async def service(*a, on_audio=None, **k):
        on_audio(b"one")
        await asyncio.sleep(0.05)
        on_audio(b"two")
    ok, ((clip, had),), path = _opening(monkeypatch, tmp_path, service)
    assert ok and had == b"one" and clip.done and open(path, "rb").read() == b"onetwo"


def test_a_late_opening_is_asked_for_again_and_the_two_are_not_mixed(monkeypatch, tmp_path):
    asked = []

    async def service(*a, on_audio=None, **k):
        asked.append(1)
        slow = len(asked) == 1
        await asyncio.sleep(0.15 if slow else 0.02)
        for _ in range(3):
            on_audio(b"slow" if slow else b"fast")
            await asyncio.sleep(0.05)
    ok, emitted, path = _opening(monkeypatch, tmp_path, service)
    assert ok and len(asked) == 2 and len(emitted) == 1 and open(path, "rb").read() == b"fastfastfast"


def test_no_answer_leaves_it_to_the_ordinary_way(monkeypatch, tmp_path):
    async def service(*a, **k): raise ConnectionError
    ok, emitted, _ = _opening(monkeypatch, tmp_path, service)
    assert not ok and not emitted


def test_a_line_that_breaks_off_is_completed(monkeypatch, tmp_path):
    async def service(*a, on_audio=None, **k):
        on_audio(b"wh")
        await asyncio.sleep(0.02)
        raise ConnectionError
    ok, ((clip, _),), _ = _opening(monkeypatch, tmp_path, service)
    assert ok and clip.data == b"whole" and clip.done


# ── The head start on transcribing ──

def _pauses(probabilities):
    scores, calls = iter(probabilities), []
    pcm = sd.record_utterance(lambda n: bytes(n * 2), lambda w: next(scores, 0.0), start_timeout=5, pause=0.7,
                              on_pause=lambda heard: calls.append(len(heard)))
    return calls, len(pcm)


def test_the_head_start_has_everything_you_said():
    (heard,), total = _pauses([0.9] * 30)
    assert total - heard == pytest.approx(0.4 * 32000, abs=2100)        # only the rest of the pause is missing


def test_going_on_after_a_breath_makes_a_new_one_a_crackle_does_not():
    assert len(_pauses([0.9] * 30 + [0.0] * 12 + [0.9] * 20)[0]) == 2
    assert len(_pauses([0.9] * 30 + [0.0] * 12 + [0.9] + [0.0] * 60)[0]) == 1


@pytest.mark.parametrize("left, tries", [(None, 0), (20, 0), (90, 2)])
def test_the_allowance_is_not_spent_on_guesses(monkeypatch, left, tries):
    asked = []
    monkeypatch.setattr(stt, "_groq_models", lambda: ["whisper-large-v3"])
    monkeypatch.setattr(stt, "_left_today", {} if left is None else {"whisper-large-v3": left})
    monkeypatch.setattr(stt, "_get_groq_client", lambda: object())
    monkeypatch.setattr(stt, "_ask_whisper", lambda audio, reply: asked.append(1) or ("answer", "m"))
    early = stt._HeadStart()
    for _ in range(4):
        early(b"\0" * 3200)
    time.sleep(0.1)
    assert len(asked) == tries and early.job is None        # the last pause had none: it is transcribed the ordinary way


# ── A task that takes a while ──

@pytest.fixture
def quick_patience(monkeypatch):
    monkeypatch.setattr(alfred, "PATIENCE", 0.1)
    monkeypatch.setattr(agent_brain, "working", False)
    monkeypatch.setattr(agent_brain, "asked_to_wait", False)


def test_he_says_he_is_on_it_once(quick_patience, monkeypatch):
    monkeypatch.setattr(agent_brain, "working", True)
    sentences = queue.Queue()
    assert alfred.first_words(sentences) in [p.format(h="sir") for p in voice_engine.WAIT_PHRASES]
    said = []
    agent_brain._Job._say_wait(SimpleNamespace(persona=SimpleNamespace(honorific="sir")), SimpleNamespace(spoken=False, say=said.append))
    assert said == []                       # not again from the agent


def test_in_a_conversation_he_just_answers(quick_patience):
    sentences = queue.Queue()
    threading.Timer(0.4, sentences.put, ["Good evening."]).start()
    assert alfred.first_words(sentences) == "Good evening."
