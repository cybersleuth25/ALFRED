"""Tests for aec_engine's pure logic and barge-in decisions (no mic, no speakers)."""
import time

import numpy as np
import pytest

import aec_engine
import barge_in_engine

RATE = aec_engine.RATE


def speech_like(seconds, seed):
    """Noise with a syllable-rate (3–6 Hz) envelope, roughly how speech energy moves."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    env = np.abs(np.sin(2 * np.pi * rng.uniform(3, 6) * t + rng.uniform(0, 3))) ** 2
    env *= np.repeat(rng.uniform(0.2, 1.0, n // 1600 + 1), 1600)[:n]
    return rng.normal(0, 3000, n) * env


def room(sig, delay, seed=0):
    """Speaker->mic path: delay, a short reverb tail, ~-7 dB attenuation, plus mic noise."""
    rng = np.random.default_rng(seed)
    ir = np.exp(-np.arange(800) / 150.0) * rng.normal(0, 1, 800)
    wet = np.convolve(sig, ir)[: len(sig)] * 0.05
    out = np.zeros_like(sig)
    out[delay:] = wet[: len(sig) - delay]
    return out + rng.normal(0, 30, len(sig))


class TestEchoScore:
    def test_delayed_reverberant_playback_is_echo(self):
        ref = speech_like(2.0, seed=1)
        max_lag = 8000
        delay = 3200  # 200 ms
        mic = room(ref, delay)[max_lag:]                # mic window starts max_lag into playback
        assert aec_engine.is_echo(mic, ref, max_lag=max_lag)

    def test_independent_voice_is_not_echo(self):
        ref = speech_like(2.0, seed=1)
        user = speech_like(2.0, seed=7)[: len(ref) - 8000]
        assert not aec_engine.is_echo(user, ref, max_lag=8000)

    def test_silence_scores_zero(self):
        ref = speech_like(1.5, seed=2)
        assert aec_engine.echo_score(np.zeros(8000), ref, 4000) == 0.0
        assert aec_engine.echo_score(speech_like(0.5, 3), np.zeros(16000), 4000) == 0.0

    def test_too_short_inputs_score_zero(self):
        assert aec_engine.echo_score(np.ones(100), np.ones(100), 0) == 0.0


class TestInterruptGate:
    def test_voice_well_above_echo_floor_counts(self):
        g = aec_engine.InterruptGate()
        for _ in range(30):
            g.feed(80)               # residual echo after AEC
        assert not g.voice_present()
        g.feed(1500)                 # user says "stop"
        assert g.voice_present()
        assert g.should_interrupt(True)
        assert not g.should_interrupt(False)

    def test_loud_echo_floor_raises_the_bar(self):
        g = aec_engine.InterruptGate()
        for _ in range(50):
            g.feed(900)              # no AEC: Alfred's own voice is loud at the mic
        g.feed(1200)                 # his louder syllable is not enough
        assert not g.voice_present()
        g.feed(4000)
        assert g.voice_present()

    def test_floor_ignores_short_bursts(self):
        g = aec_engine.InterruptGate()
        for _ in range(20):
            g.feed(50)
        g.feed(3000)
        assert g.floor < 200


class TestUsersInterrupt:
    def gate(self, loud):
        g = aec_engine.InterruptGate()
        for _ in range(20):
            g.feed(60)
        g.feed(2000 if loud else 70)
        return g

    def decide(self, text, loud=True, cancelling=True, self_echo=False, own_echo=False):
        return barge_in_engine._is_users_interrupt(
            text, self.gate(loud), cancelling, lambda t: self_echo, lambda: own_echo)

    def test_user_says_stop_under_aec(self):
        assert self.decide("stop")

    def test_short_keyword_trusted_under_aec_even_if_alfred_said_it(self):
        # Alfred's sentence contains "stop", but AEC + real voice energy => it's the user.
        assert self.decide("alfred stop", self_echo=True)

    def test_quiet_keyword_is_residual_echo(self):
        assert not self.decide("stop", loud=False)

    def test_long_phrase_matching_alfreds_speech_rejected(self):
        assert not self.decide("shall i stop the music", self_echo=True)

    def test_without_aec_text_echo_check_applies(self):
        assert not self.decide("stop", cancelling=False, self_echo=True)

    def test_without_aec_correlated_audio_rejected(self):
        assert not self.decide("stop", cancelling=False, own_echo=True)
        assert self.decide("stop", cancelling=False)


class TestPlaybackReference:
    def make(self, clips):
        ref = aec_engine.PlaybackReference(rate=RATE)
        ref._loader = lambda path: clips[path]
        return ref

    def test_segment_places_clip_on_timeline(self):
        clip = np.arange(1, RATE + 1, dtype=np.float64)       # 1 s
        ref = self.make({"a.wav": (clip, RATE)})
        ref.on_playback("a.wav", 100.0)
        seg = ref.segment(99.5, 1.0)                           # 0.5 s silence then clip start
        assert np.all(seg[: RATE // 2] == 0)
        assert seg[RATE // 2] == 1.0
        assert ref.recently_playing(100.2)

    def test_stopped_clip_is_truncated(self):
        clip = np.ones(RATE * 2)
        ref = self.make({"a.wav": (clip, RATE)})
        ref.on_playback("a.wav", 10.0)
        ref.on_playback(None, 10.5)                            # barge-in cut it at 0.5 s
        seg = ref.segment(10.0, 2.0)
        assert seg[: RATE // 2].sum() == RATE // 2
        assert seg[RATE // 2:].sum() == 0
        assert not ref.recently_playing(12.0)

    def test_resamples_tts_rate(self):
        clip = np.ones(24000)                                  # Kokoro: 1 s at 24 kHz
        ref = self.make({"k.wav": (clip, 24000)})
        ref.on_playback("k.wav", 0.0)
        assert ref.segment(0.0, 1.0).sum() == pytest.approx(RATE, rel=0.01)

    def test_unreadable_file_is_ignored(self):
        ref = aec_engine.PlaybackReference()
        ref._loader = lambda p: (_ for _ in ()).throw(IOError("nope"))
        ref.on_playback("missing.mp3", 1.0)
        assert ref.segment(1.0, 0.1).sum() == 0


class FakeSource:
    def __init__(self):
        self.n = 0
        self.closed = False

    def pull(self):
        self.n += 1
        return np.full(160, self.n, dtype=np.int16).tobytes()

    def close(self):
        self.closed = True


class TestCaptureHub:
    def test_readers_share_one_source_and_get_identical_audio(self, monkeypatch):
        hub = aec_engine._CaptureHub()
        src = FakeSource()

        def fake_open():
            hub.backend = "fake"
            return src
        monkeypatch.setattr(hub, "_open_source", fake_open)
        a, b = hub.subscribe(), hub.subscribe()
        try:
            da, db = a.read(800, timeout=2), b.read(800, timeout=2)
            assert len(da) == len(db) == 1600
            assert da == db
        finally:
            a.close()
            b.close()
            hub.alive = False
            time.sleep(0.05)

    def test_aec_switch(self, monkeypatch):
        monkeypatch.setenv("STT_AEC", "off")
        assert not aec_engine.aec_enabled()
        monkeypatch.setenv("STT_AEC", "on")
        assert aec_engine.aec_enabled()
        monkeypatch.delenv("STT_AEC")
        assert aec_engine.aec_enabled()


def test_user_talking_over_echo_is_not_pure_echo():
    ref = speech_like(2.5, seed=4)
    echo = room(ref, 2400)[8000:]
    user = speech_like(len(echo) / RATE, seed=99)[: len(echo)]  # ~2x the echo level, as at the mic
    assert aec_engine.is_echo(echo, ref, max_lag=8000)
    assert not aec_engine.is_echo(echo + user, ref, max_lag=8000)
