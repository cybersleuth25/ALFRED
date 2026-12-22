import numpy as np

import stt_guard
from stt_guard import is_whisper_hallucination, speech_rms

LOUD = 5000.0
QUIET = 100.0


def seg(nsp=0.05, lp=-0.2):
    return [{"no_speech_prob": nsp, "avg_logprob": lp}]


def test_real_commands_pass():
    for text in ["Play Believer by Imagine Dragons", "what's on my calendar today", "Alfred, lock the PC",
                 "मौसम कैसा है", "kal ka weather batao"]:
        assert not is_whisper_hallucination(text, seg(), LOUD), text


def test_punctuation_and_foreign_script_are_dropped():
    for text in [".", "...", "耳朵", "ありがとう", "   "]:
        assert is_whisper_hallucination(text, seg(), LOUD), text


def test_whisper_says_no_speech():
    assert is_whisper_hallucination("I'm going to go to the master.", seg(nsp=0.8), LOUD)
    assert is_whisper_hallucination("I am not sure what I am doing", seg(lp=-1.4), LOUD)


def test_stock_phrase_dropped_when_quiet_or_unsure_but_kept_when_clear():
    assert is_whisper_hallucination("I'm going to go to the next slide.", seg(nsp=0.3), LOUD)
    assert is_whisper_hallucination("Thank you.", seg(), QUIET)
    assert not is_whisper_hallucination("Thank you.", seg(nsp=0.02, lp=-0.1), LOUD)


def test_own_prompt_read_back_is_dropped():
    # 2026-12-22: he heard this and answered with a lecture on Indian English
    assert is_whisper_hallucination("Indian English, Sotify, Sotify, Sotify, Sotify.", seg(), LOUD)
    assert is_whisper_hallucination(stt_guard.WHISPER_PROMPT, seg(), LOUD)
    assert is_whisper_hallucination("Mihir, Chikmagaluru.", seg(), LOUD)
    assert is_whisper_hallucination("Chikmagaluru.", seg(), LOUD)
    assert is_whisper_hallucination("Aplausos", seg(nsp=0.0, lp=-0.88), LOUD)  # measured on plain noise


def test_names_and_repeats_in_real_speech_are_kept():
    for text in ["Jarvis", "Friday", "Hey Jarvis", "theek hai, Jarvis", "accha batao", "Spotify", "open Spotify", "Any news on Chikkamagaluru?", "Alfred, play Spotify",
                 "stop stop stop stop", "no no no no", "remind me on Friday"]:
        assert not is_whisper_hallucination(text, seg(), LOUD), text


def test_speech_rms_ignores_trailing_silence():
    rng = np.random.default_rng(0)
    speech = rng.normal(0, 3000, 16000 // 2)      # 0.5 s of speech
    silence = rng.normal(0, 60, 16000 * 2)        # 2 s of quiet room
    clip = np.concatenate([speech, silence])
    assert speech_rms(clip) > stt_guard.MIN_SPEECH_RMS * 3
    assert speech_rms(silence) < stt_guard.MIN_SPEECH_RMS
