"""
Whisper hallucination guard for Alfred's speech-to-text.

On silence, room noise or our own speaker bleed, Whisper invents stock phrases
("Thank you.", "I'm going to go to the next slide.") or switches script ("耳朵").
Alfred then answers them and appears to talk to himself. Everything here is pure
(no mic / model imports) so it can be unit-tested.
"""
import os
import re
from difflib import SequenceMatcher

MIN_SPEECH_RMS = int(os.getenv("STT_MIN_SPEECH_RMS", "300"))  # 16-bit PCM; quiet room ≈ 50–200
NO_SPEECH_PROB_MAX = 0.6
AVG_LOGPROB_MIN = -1.0

# Names Whisper would otherwise misspell, plus a few Hinglish words: without them it writes
# Hinglish in Urdu script, which _allowed_script drops. Never describe the audio here: Whisper treats the prompt as
# earlier speech and reads it back on unclear audio, so descriptive wording in it ("Indian English
# accents, Spotify song titles") comes out as a command and gets answered.
_CALL_NAMES = ("Alfred", "Jarvis", "Friday")
_OTHER_NAMES = ("Mihir", "Chikkamagaluru")
_HINGLISH_HINT = ("accha", "theek hai", "batao")
WHISPER_PROMPT = ", ".join(_CALL_NAMES + _OTHER_NAMES + _HINGLISH_HINT) + "."
_HALLUCINATION_PHRASES = {
    "thank you", "thank you very much", "thanks", "thanks for watching", "thank you for watching",
    "please subscribe", "subscribe", "like and subscribe", "bye", "bye bye", "goodbye", "you",
    "okay", "ok", "hmm", "uh", "um", "so", "yeah", "oh", "the end",
    "im going to go to the next slide", "next slide", "see you next time", "see you in the next video",
    "subtitles by the amaraorg community", "aplausos", "applause",
}


# From the ends of videos it was trained on. Nobody says these to him, however sure it sounds.
_NEVER_SAID = {"thanks for watching", "thank you for watching", "please subscribe", "like and subscribe",
               "see you next time", "see you in the next video", "subtitles by the amaraorg community"}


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


def is_prompt_echo(words: list) -> bool:
    """Nothing but (roughly) words from our own prompt. A lone "Jarvis" and "theek hai, Jarvis" are
    kept, because people say those; your own name or city with nothing else is not a command."""
    def near(word, names):
        return any(SequenceMatcher(None, word, n.lower()).ratio() >= 0.8 for n in names)
    if len(words) >= 2 and all(near(w, _CALL_NAMES) for w in words):
        return True
    hint = tuple(" ".join(_HINGLISH_HINT).split())
    return any(near(w, _OTHER_NAMES) for w in words) and all(
        near(w, _CALL_NAMES + _OTHER_NAMES + hint) for w in words
    )


_RE_PROPER = re.compile(r"(?<![.!?:]\s)(?<!^)\b[A-Z][a-z]{4,}(?:\s+[A-Z][a-z]{3,})?")


def names_in(text: str, limit: int = 6) -> list:
    """Names of people and places in what he just said: likely to come back in the next question, and
    exactly what a transcriber gets wrong when nobody tells it ("chicken manure" for Chikkamagaluru)."""
    return list(dict.fromkeys(_RE_PROPER.findall(text or "")))[:limit]


def _projects(limit: int = 20) -> list:
    """The user's own project folders, next to this one: made-up words no transcriber can know."""
    try:
        from tools import folders
        names = []
        for path in sorted(folders.projects().values(), key=folders.last_worked_on, reverse=True):
            for n in (path.name, folders.title(path)):
                if re.fullmatch(r"(?=.{4,22}$)[A-Za-z]+(?:[ -][A-Za-z]+){0,2}", n) and n.lower() not in ("wild", "muslim", "new folder", *(k.lower() for k in names)):
                    names.append(n)
        return names[:limit]
    except Exception:
        return []


# Words he is told to expect. Whisper reads only the last couple of hundred tokens, so this stays short.
# STT_VOCABULARY in .env: names of people, places and things you talk about, separated by commas.
VOCABULARY = list(dict.fromkeys([
    *(w.strip() for w in os.getenv("STT_VOCABULARY", "").split(",") if w.strip()), *_projects(),
    "VS Code", "Claude Code", "WhatsApp", "Spotify", "YouTube"]))[:36]


def _worked_on() -> list:
    """The projects Claude Code was last given: the likeliest names to be said next."""
    try:
        from tools import coding_jobs
        return list(dict.fromkeys(j["name"] for _, j in sorted(coding_jobs._jobs().items(), reverse=True)))[:3]
    except Exception:
        return []


def whisper_prompt(recent_reply: str = "") -> str:
    return ", ".join(dict.fromkeys([*_CALL_NAMES, *_OTHER_NAMES, *VOCABULARY, *_worked_on(), *names_in(recent_reply), *_HINGLISH_HINT])) + "."


def only_repeats(text: str, names: list) -> bool:
    """Two or more words, all of them from `names`: the hint read back, not something said."""
    words = re.findall(r"\w+", (text or "").lower())
    known = set(re.findall(r"\w+", " ".join(names).lower()))
    return len(words) >= 2 and bool(known) and all(w in known for w in words)


def is_stuck_loop(words: list) -> bool:
    """The same word four times running. Short words are exempt: people do say "no no no no"
    and "stop stop stop stop"."""
    return any(len(words[i]) >= 5 and len(set(words[i:i + 4])) == 1 for i in range(len(words) - 3))


def is_whisper_hallucination(text: str, segments=None, rms: float = float("inf")) -> bool:
    """True when a Whisper transcript is almost certainly not something the user said."""
    norm = re.sub(r"[^\w\s]", "", (text or "").lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    if not norm or not _allowed_script(text):
        return True
    if norm in _NEVER_SAID:
        return True
    words = norm.split()
    if is_prompt_echo(words) or is_stuck_loop(words):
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
