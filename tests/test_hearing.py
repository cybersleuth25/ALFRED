"""Hearing the user and nothing else. The cases marked "log" happened on 22 December 2026."""
import json
import time

import pytest

import aec_engine
import barge_in_engine
import directed_speech_engine
import shared
import speech_detector as sd
import stt_engine as stt
import voice_engine

STEP = sd.WINDOW / sd.RATE


def _record(probabilities, **options):
    """Run record_utterance over scripted speech probabilities; window n is filled with byte n."""
    scores = iter(probabilities)
    count = iter(range(10 ** 6))
    options = {"start_timeout": 5, "pause": 0.3, **options}
    pcm = sd.record_utterance(lambda n: bytes([next(count) % 256]) * (n * 2), lambda window: next(scores, 0.0), **options)
    return None if pcm is None else [pcm[i] for i in range(0, len(pcm), sd.WINDOW * 2)]


def test_noise_alone_is_never_recorded():
    assert _record([0.1, 0.3, 0.05] * 100) is None


def test_the_first_word_is_not_cut_off():
    windows = _record([0.0] * 30 + [0.9] * 20)
    assert windows[0] <= 30 - 10            # starts a third of a second or more before the voice was certain
    assert 49 in windows                    # and goes on to the end


def test_a_tap_is_not_an_utterance_but_what_follows_it_is_heard():
    windows = _record([0.0] * 5 + [0.9, 0.9, 0.0] + [0.0] * 40 + [0.9] * 20)
    assert windows and windows[-1] > 60 and windows[0] > 20


def test_a_pause_within_a_sentence_does_not_end_it():
    windows = _record([0.9] * 20 + [0.1] * 6 + [0.9] * 20, pause=0.3)
    assert 45 in windows


def test_an_utterance_has_a_longest_length():
    assert len(_record([0.9] * 500, max_seconds=2)) * STEP == pytest.approx(2, abs=0.1)


def test_detector_ignores_hiss():
    np = pytest.importorskip("numpy")
    pytest.importorskip("silero_vad")
    detector = sd.SpeechDetector()
    hiss = np.random.default_rng(1).normal(0, 400, sd.RATE * 2).astype(np.int16).tobytes()
    assert max(detector.feed(hiss[i:i + 3200]) for i in range(0, len(hiss), 3200)) < sd.START


@pytest.mark.parametrize("said, request_", [
    ("Alfred, what's the weather tomorrow?", "what's the weather tomorrow?"),
    ("Hey Jarvis, play some lofi music.", "play some lofi music."),
    ("What's the time, Alfred?", "What's the time"),
    ("Friday, tell me a joke.", "tell me a joke."),
    ("Alfred.", ""),
    ("Hey, Alfred", ""),
    ("जार्विस, कल का मौसम बताओ", "कल का मौसम बताओ"),
    ("Our friend is coming to the college tomorrow.", None),
    ("We should clean it on Friday evening.", None),
    ("The deadline is on Friday and nobody has started.", None),
    ("I wake up at seven.", None),
    ("", None),
])
def test_request_said_together_with_his_name(said, request_):
    assert stt.after_name(said) == request_


class _Room:
    def read(self, n, exception_on_overflow=False):
        return b"\0" * (n * 2)


@pytest.fixture
def wake(monkeypatch):
    monkeypatch.setattr(sd, "SpeechDetector", lambda: lambda window: 0.0)
    monkeypatch.setattr(stt, "_checked_at", [])
    monkeypatch.setattr(stt, "last_groq_error", None)
    monkeypatch.setattr(shared, "wake_command", "")
    monkeypatch.delenv("SPEAKER_VERIFICATION", raising=False)

    class Names:
        def __init__(self, text): self.text = text
        def AcceptWaveform(self, data): return False
        def PartialResult(self): return json.dumps({"partial": self.text})

    def run(transcript, free_text="how friend is coming", error=None, names=""):
        def transcribe(audio, **options):
            stt.last_groq_error = error
            return transcript
        monkeypatch.setattr(stt, "_transcribe_with_groq", transcribe)
        monkeypatch.setattr(stt, "_transcribe_elsewhere", lambda audio: transcript)
        return stt._finish_wake(_Room(), b"\0" * 3200, free_text, Names(names))
    return run


def test_name_and_request_in_one_breath(wake):
    assert wake("Alfred, open my notes.")
    assert shared.wake_command == "open my notes."


def test_other_talk_does_not_wake_him(wake):
    assert not wake("Our friend is coming tomorrow.")
    assert not wake("Our friend is coming tomorrow.", free_text="alfred is coming tomorrow")
    assert shared.wake_command == ""


def test_just_his_name_wakes_him_without_a_transcription(wake, monkeypatch):
    monkeypatch.setattr(stt, "_checked_at", [1e18] * stt._CHECKS_PER_MINUTE)       # none allowed
    assert wake("L3", free_text="three", names="alfred")
    assert wake("L3", free_text="he died of it", names="hey jarvis")
    assert not wake("L3", free_text="three", names="alfred for the")


def test_he_still_wakes_when_transcription_is_down(wake):
    assert wake("", free_text="alfred what's the weather", error="APIConnectionError")
    assert not wake("", free_text="how friend is coming", error="APIConnectionError")


def test_doubtful_names_do_not_spend_the_whisper_allowance(wake, monkeypatch):
    wake("Our friend is coming.")
    monkeypatch.setattr(stt, "_transcribe_with_groq", lambda *a, **k: pytest.fail("spent on small talk"))
    assert not stt._finish_wake(_Room(), b"\0" * 3200, "how friend is coming")


def test_when_one_allowance_is_used_up_the_other_model_answers(monkeypatch):
    class UsedUp(Exception):
        status_code = 429
        response = type("R", (), {"headers": {"retry-after": "600"}})
    asked = []

    class Client:
        class audio:
            class transcriptions:
                @staticmethod
                def create(model, **kwargs):
                    asked.append(model)
                    if model.endswith("turbo"):
                        raise UsedUp()
                    return type("T", (), {"text": "open my notes", "segments": [{"avg_logprob": -0.1, "no_speech_prob": 0.0}]})()
    monkeypatch.setattr(stt, "_get_groq_client", lambda: Client)
    monkeypatch.setattr(stt, "_resting_until", {})
    monkeypatch.setenv("STT_MODEL", "whisper-large-v3-turbo")
    audio = stt.sr.AudioData(b"\0\1" * 16000, 16000, 2)
    assert stt._transcribe_with_groq(audio, known_speech=True) == "open my notes"
    assert stt._transcribe_with_groq(audio, known_speech=True) == "open my notes"
    assert asked == ["whisper-large-v3-turbo", "whisper-large-v3", "whisper-large-v3"]      # not asked again while it rests


def test_a_busy_room_cannot_use_up_the_transcriptions(wake):
    for _ in range(stt._CHECKS_PER_MINUTE):
        wake("Our friend is coming.")
    assert not wake("Alfred, open my notes.")                                      # over the limit: not asked
    assert wake("Alfred, open my notes.", free_text="alfred open my notes")        # the offline model is sure


def test_voice_verification_covers_every_way_of_waking_him(wake, monkeypatch):
    class Recognizer:
        def __init__(self, *args): pass
        def SetSpkModel(self, model): pass
        def AcceptWaveform(self, data): return False
        def FinalResult(self): return json.dumps({"spk": [0.0, 1.0]})
    monkeypatch.setattr(stt, "KaldiRecognizer", Recognizer)
    monkeypatch.setattr(stt, "_vosk_spk_model", object())
    monkeypatch.setattr(voice_engine, "speak", lambda text: None)
    monkeypatch.setenv("SPEAKER_VERIFICATION", "true")
    monkeypatch.setattr(stt, "_authorized_voice", [1.0, 0.0])
    assert not wake("Alfred, open my notes.")
    assert not wake("Alfred.", names="alfred")
    monkeypatch.setattr(stt, "_authorized_voice", [0.1, 1.0])
    assert wake("Alfred, open my notes.")


@pytest.fixture
def awake(monkeypatch):
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_first_command", False)
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, []))
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda text: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: 0.0)


def test_a_question_in_conversation_is_answered(awake):
    assert directed_speech_engine.is_speech_directed("Any news on Chikmangaluru?")[0]             # log: thrown away as side-talk
    assert not directed_speech_engine.is_speech_directed("Bro, did you see the match?")[0]


def test_what_follows_his_name_is_for_him(awake, monkeypatch):
    said = "the thing i started yesterday with the blue folder on the desktop"
    assert not directed_speech_engine.is_speech_directed(said)[0]
    monkeypatch.setattr(shared, "awaiting_first_command", True)
    assert directed_speech_engine.is_speech_directed(said)[0]


@pytest.mark.parametrize("bluetooth, expected", [(True, "plain"), (False, "cancelled")])
def test_no_echo_canceller_over_bluetooth(monkeypatch, bluetooth, expected):
    monkeypatch.setattr(aec_engine, "aec_enabled", lambda: True)
    monkeypatch.setattr(aec_engine, "install_playback_hook", lambda: None)
    monkeypatch.setattr(aec_engine, "output_is_bluetooth", lambda: bluetooth)
    monkeypatch.setattr(aec_engine, "open_plain_stream", lambda: "plain")
    monkeypatch.setattr(aec_engine, "open_stream", lambda: "cancelled")
    assert barge_in_engine._open_mic() == (expected, None)


@pytest.mark.parametrize("text, sure, google, expected, others", [
    ("Any news on chicken manure?", -0.73, "any news on Chikkamagaluru", "Any news on chicken manure?", ["any news on Chikkamagaluru"]),
    ("Open my notes.", -0.7, "open my notes", "Open my notes.", []),            # they agree
    ("Open my notes.", -0.2, None, "Open my notes.", []),                       # sure: nobody else is asked
    ("Aarohana, Frizzum.", -1.25, "alfred feels dumb", "alfred feels dumb", []),
    ("Any news on Hassan?", -0.8, "", "Any news on Hassan?", []),
])
def test_when_whisper_is_unsure(monkeypatch, text, sure, google, expected, others):
    segment = {"avg_logprob": sure, "no_speech_prob": 0.01}
    asked = []

    def create(**kw):
        asked.append(kw)
        return type("R", (), {"text": text, "segments": [segment]})
    client = type("C", (), {"audio": type("A", (), {"transcriptions": type("T", (), {"create": staticmethod(create)})})})
    monkeypatch.setattr(stt, "_get_groq_client", lambda: client)
    monkeypatch.setattr(stt, "_resting_until", {})
    monkeypatch.setattr(stt, "_second_reading", lambda audio: pytest.fail("asked") if google is None else google)
    audio = stt.sr.AudioData(b"\x00\x10" * 16000, 16000, 2)
    assert stt._transcribe_with_groq(audio, known_speech=True) == expected
    assert shared.heard_otherwise == others
    assert asked[0]["language"] == "en" and len(asked) == 1


def test_called_softly_and_google_hears_nothing(wake, monkeypatch):
    monkeypatch.setattr(stt, "_whisper_checked_at", [])
    monkeypatch.setattr(stt, "_transcribe_with_groq", lambda *a, **k: "Alfred, are you there?")
    monkeypatch.setattr(stt, "_transcribe_elsewhere", lambda audio: "")
    assert stt._finish_wake(_Room(), b"\0" * 3200, "how friend")
    assert shared.wake_command == "are you there?"
    monkeypatch.setattr(stt, "_whisper_checked_at", [time.time()] * 3)
    assert not stt._finish_wake(_Room(), b"\0" * 3200, "how friend")


# ── A quick answer: "sign into my calendar" said right after his "What do you require?" arrived as "to my calendar" ──

def test_a_voice_already_there_brings_the_moment_before_with_it():
    before = b"\xfe" * sd.WINDOW * 2
    assert _record([0.9] * 20, lead_in=before)[0] == 0xFE
    assert 0xFE not in _record([0.0] * 30 + [0.9] * 20, lead_in=before)       # he was silent: nothing to add


class _Hub:
    alive = True

    def _unsubscribe(self, reader): pass


@pytest.fixture
def ear(monkeypatch):
    """The conversation's mic, open while he speaks. Second n of the sound is filled with n."""
    reader = aec_engine._Reader(_Hub())
    monkeypatch.setattr(stt, "_ear", reader)
    monkeypatch.setattr(stt, "_ear_used_at", time.time() - 3)
    reader._push(b"".join(bytes([tenth, 0]) * 1600 for tenth in range(30)))         # the last 3 seconds
    return reader


def test_what_you_say_as_he_finishes_is_kept(ear, monkeypatch):
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda ended=time.time() - 1.0: ended)
    found, lead_in = stt._open_ear()
    assert found is ear and len(lead_in) == pytest.approx(stt._LEAD_IN * 32000, abs=1600)
    first = ear.read(1600)[0]                       # he ended at 2.0 s; his voice has left the room by 2.35 s
    assert 22 <= first <= 24


def test_the_mic_is_not_emptied_when_he_has_not_spoken(ear, monkeypatch):
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: 0.0)
    assert stt._open_ear() == (ear, b"") and ear.read(1600)[0] == 0


@pytest.mark.parametrize("his, heard, meant", [
    ("Good to have you back, sir.", "Sir. Sign into my calendar.", "Sign into my calendar."),
    ("What do you require?", "quire? Sign into my calendar.", "Sign into my calendar."),
    ("Good to have you back, sir.", "Sir, yes.", "yes."),
    ("Shall I play it?", "Play it.", "Play it."),               # an answer in his words, not his echo
    ("What do you require?", "Sign into my calendar.", "Sign into my calendar."),
    ("", "Sign into my calendar.", "Sign into my calendar."),
])
def test_the_end_of_his_sentence_is_taken_off_yours(monkeypatch, his, heard, meant):
    monkeypatch.setattr(voice_engine, "recently_spoken", lambda: his)
    assert stt.without_his_last_words(heard) == meant


@pytest.mark.parametrize("level, going_on", [(3000, True), (300, False)])
def test_he_does_not_talk_over_whoever_called_him(ear, monkeypatch, level, going_on):
    monkeypatch.setattr(sd, "SpeechDetector", lambda: lambda window: 0.9)
    monkeypatch.setattr(stt, "_name_level", 3000.0)             # the television is quieter than the voice that called
    ear.flush()
    assert not stt.still_talking()
    ear._push(level.to_bytes(2, "little") * 8000)
    assert stt.still_talking() is going_on


def test_he_has_finished_when_his_voice_has(tmp_path):
    import numpy as np
    import soundfile as sf
    clip = str(tmp_path / "clip.wav")
    sf.write(clip, np.concatenate([np.full(16000, 0.3), np.zeros(16000)]), 16000)
    assert voice_engine._sound_length(clip) == pytest.approx(1.0, abs=0.01)
    assert voice_engine._sound_length(str(tmp_path / "missing.wav")) == float("inf")


@pytest.mark.parametrize("position, expected", [("1106", 0.3), ("0", 0.6)])
def test_a_short_word_is_played_to_its_end(monkeypatch, position, expected):
    """Windows says 1106 ms from the start on; and a sleeping loudspeaker starts late."""
    import asyncio
    begun = time.time()

    def mci(command, buffer, *_):
        if buffer is None:
            return
        late = time.time() - begun > 0.6
        buffer.value = "playing" if "mode" in command else "900" if late else position
    monkeypatch.setattr(voice_engine, "_sound_length", lambda path: 0.3 - voice_engine.AFTER_LAST_SOUND)
    voice_engine._stop_flag.clear()
    voice_engine._pause_flag.clear()

    class Buffer:
        value = ""
    asyncio.run(voice_engine._play_out(mci, Buffer(), "clip.mp3"))
    assert time.time() - begun == pytest.approx(expected, abs=0.15)
