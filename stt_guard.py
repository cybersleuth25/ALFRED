"""
Whisper hallucination guard for Alfred's speech-to-text.

On silence, room noise or our own speaker bleed, Whisper invents stock phrases
("Thank you.", "I'm going to go to the next slide.") or switches script ("耳朵").
Alfred then answers them and appears to talk to himself. Everything here is pure
(no mic / model imports) so it can be unit-tested.
"""
import os
import re

MIN_SPEECH_RMS = int(os.getenv("STT_MIN_SPEECH_RMS", "300"))  # 16-bit PCM; quiet room ≈ 50–200
NO_SPEECH_PROB_MAX = 0.6
AVG_LOGPROB_MIN = -1.0
_HALLUCINATION_PHRASES = {
    "thank you", "thank you very much", "thanks", "thanks for watching", "thank you for watching",
    "please subscribe", "subscribe", "like and subscribe", "bye", "bye bye", "goodbye", "you",
    "okay", "ok", "hmm", "uh", "um", "so", "yeah", "oh", "the end",
    "im going to go to the next slide", "next slide", "see you next time", "see you in the next video",
    "subtitles by the amaraorg community",
}


def audio_rms(audio) -> float:
    """Loudness of the speech in a speech_recognition AudioData: RMS of its loudest 30% of
    30 ms frames, so the silence before/after a short phrase doesn't drag it down."""
    try:
        import numpy as np
        pcm = np.frombuffer(audio.get_raw_data(convert_rate=16000, convert_width=2), dtype=np.int16)
        return speech_rms(pcm)
    except Exception:
        return float("inf")  # can't measure -> don't block


def speech_rms(pcm) -> float:
    import numpy as np
    pcm = np.asarray(pcm, dtype=np.float64)
    frame = 480  # 30 ms at 16 kHz
    n = len(pcm) // frame
    if n == 0:
        return float(np.sqrt(np.mean(pcm ** 2))) if len(pcm) else 0.0
    rms = np.sqrt(np.mean(pcm[: n * frame].reshape(n, frame) ** 2, axis=1))
    top = np.sort(rms)[-max(1, int(n * 0.3)):]
    return float(np.mean(top))


def _allowed_script(text: str) -> bool:
    """English/Hinglish (Latin) or Hindi (Devanagari) only; anything else is a hallucination."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    ok = sum(1 for c in letters if c.isascii() or "ऀ" <= c <= "ॿ")
    return ok / len(letters) >= 0.8


def is_whisper_hallucination(text: str, segments=None, rms: float = float("inf")) -> bool:
    """True when a Whisper transcript is almost certainly not something the user said."""
    norm = re.sub(r"[^\w\s]", "", (text or "").lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    if not norm or not _allowed_script(text):
        return True

    nsp = alp = None
    if segments:
        def seg(s, key, default):
            return s.get(key, default) if isinstance(s, dict) else getattr(s, key, default)
        nsps = [seg(s, "no_speech_prob", 0.0) for s in segments]
        alps = [seg(s, "avg_logprob", 0.0) for s in segments]
        nsp = sum(nsps) / len(nsps) if nsps else None
        alp = sum(alps) / len(alps) if alps else None
        if nsp is not None and nsp > NO_SPEECH_PROB_MAX:
            return True
        if alp is not None and alp < AVG_LOGPROB_MIN and len(norm.split()) <= 12:
            return True

    # Stock phrases are only thrown away when there's other evidence it wasn't you:
    # quiet audio or a hesitant model. A clearly spoken "thank you" still gets through.
    if norm in _HALLUCINATION_PHRASES:
        quiet = rms < MIN_SPEECH_RMS * 2
        unsure = (nsp is not None and nsp > 0.2) or (alp is not None and alp < -0.6)
        return quiet or unsure or segments is None
    return False
