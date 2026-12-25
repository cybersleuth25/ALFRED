"""
Speech-to-Text Engine for Alfred.
=================================
Uses a TWO-STAGE approach to eliminate false triggers from background noise:

  Stage 1 (Wake Word): VOSK offline model — runs 100% locally, very noise-resistant.
                        Only triggers on clear speech matching "Alfred" or synonyms.
                        Background TV, music, and conversations are ignored.

  Stage 2 (Command):   Google Cloud STT — high accuracy for full sentence transcription.
                        Only activates AFTER the wake word is confirmed.
"""

import concurrent.futures
import os
import re
import sys
import json
import time
import threading

import persona_engine
import voice_engine
import shared
import aec_engine
import latency_trace

# Ensure UTF-8 console output on Windows to support Devanagari Hindi characters without crashing
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


# ── Vosk Offline Model (for wake word detection & speaker verification) ──
VOSK_MODEL_PATH = os.path.join(os.path.dirname(__file__), "vosk_model")
VOSK_SPK_MODEL_PATH = os.path.join(os.path.dirname(__file__), "vosk_spk")
AUTHORIZED_VOICE_FILE = os.path.join(os.path.dirname(__file__), "authorized_voice.json")

_vosk_model = None
_vosk_spk_model = None
_vosk_available = False
_authorized_voice = None

# Load authorized voice profile if it exists
if os.path.exists(AUTHORIZED_VOICE_FILE):
    try:
        with open(AUTHORIZED_VOICE_FILE, "r") as f:
            data = json.load(f)
            _authorized_voice = data.get("voice_vector")
            print("[STT] Authorized voice profile loaded for Speaker Verification.")
    except Exception as e:
        print(f"[STT] Could not load authorized voice profile: {e}")

try:
    from vosk import Model, SpkModel, KaldiRecognizer
    if os.path.exists(VOSK_MODEL_PATH):
        print("[STT] Loading Vosk offline model for wake word detection...")
        _vosk_model = Model(VOSK_MODEL_PATH)
        if os.path.exists(VOSK_SPK_MODEL_PATH):
            _vosk_spk_model = SpkModel(VOSK_SPK_MODEL_PATH)
            print("[STT] Vosk speaker model loaded successfully.")
        _vosk_available = True
        print("[STT] Vosk model loaded successfully.")
    else:
        print(f"[STT] Vosk model not found at {VOSK_MODEL_PATH}")
except ImportError:
    print("[STT] Vosk not installed. Wake word detection will use Google (less noise-resistant).")
except Exception as e:
    print(f"[STT] Vosk init error: {e}")

# ── Google STT (for command recognition — higher accuracy) ──
import speech_recognition as sr

recognizer = sr.Recognizer()
# How long you must be silent before Alfred decides you've finished. This is pure waiting on
# every single command, so it is the cheapest latency to win back: 0.85 felt sluggish, 0.65 cut
# people off mid-thought. Raise STT_PAUSE_SECONDS if he starts answering before you're done.
try:
    _PAUSE_SECONDS = min(2.0, max(0.4, float(os.getenv("STT_PAUSE_SECONDS", "0.7"))))
except ValueError:
    _PAUSE_SECONDS = 0.7
recognizer.pause_threshold = _PAUSE_SECONDS
recognizer.non_speaking_duration = min(0.45, _PAUSE_SECONDS)    # must not exceed pause_threshold
recognizer.dynamic_energy_threshold = True
recognizer.energy_threshold = 150         # Responsive mic calibration
recognizer.operation_timeout = None       # Don't time out mid-recognition

# ── Groq Whisper Turbo Low-Latency Engine (<250ms) ──
_groq_client = None

def _get_groq_client():
    """Lazily initializes and reuses Groq client for low-latency Whisper STT."""
    global _groq_client
    if _groq_client is None:
        api_key = os.getenv("GROQ_API_KEY")
        if api_key and not api_key.startswith("your_"):
            try:
                import groq
                # No silent retries: they waited out the rate limit, ten seconds and more, while you stood there
                if hasattr(shared.http_client(), "event_hooks"):
                    shared.http_client().event_hooks = {"request": [], "response": [_note_allowance]}
                _groq_client = groq.Groq(api_key=api_key, max_retries=0, timeout=10, http_client=shared.http_client())
            except Exception as e:
                print(f"[STT] Groq client initialization failed: {e}")
    return _groq_client


from stt_guard import MIN_SPEECH_RMS, audio_rms as _audio_rms, is_whisper_hallucination
from stt_guard import NO_SPEECH_PROB_MAX, VOCABULARY, names_in, only_repeats, whisper_prompt


last_groq_error = None      # why the last transcription gave "", if it wasn't simply silence


# Groq's free allowance is counted per model (100 transcriptions a day for each on this account), so when
# one runs out the other still has its own. A used-up model isn't asked again until it says so.
_resting_until = {}


def _groq_models() -> list:
    # The full model first: on noisy Indian English it wrote "the weather in Mudigere" and "the INTAZAAM project in
    # VS Code" where turbo wrote "the weather in mitigating" and "in Word to Store", in the same 0.3-0.4 s.
    first = os.getenv("STT_MODEL", "whisper-large-v3")
    models = dict.fromkeys((first, "whisper-large-v3", "whisper-large-v3-turbo"))
    return [m for m in models if time.time() >= _resting_until.get(m, 0)]


def _rest(model: str, error):
    try:
        wait = float(error.response.headers.get("retry-after"))
    except Exception:
        wait = 60.0
    _resting_until[model] = time.time() + min(max(wait, 5.0), 900.0)
    print(f"[STT] {model} has no allowance left for now; trying the next one.")


UNSURE_LOGPROB = -0.55      # below this Whisper is guessing, and Google is asked what it makes of it


def _second_reading(audio) -> str:
    try:
        text = recognizer.recognize_google(audio, language=os.getenv("STT_PRIMARY_LANGUAGE", "en-IN")).strip()
        return "" if is_whisper_hallucination(text, []) else text
    except Exception as e:
        if not isinstance(e, sr.UnknownValueError):
            print(f"[STT] No second reading: {type(e).__name__}")
        return ""


def _confidence(resp):
    segments = getattr(resp, "segments", None) or (getattr(resp, "model_extra", None) or {}).get("segments") or []
    values = [s.get("avg_logprob", 0.0) if isinstance(s, dict) else getattr(s, "avg_logprob", 0.0) for s in segments]
    return segments, (sum(values) / len(values) if values else 0.0)


def _ask_whisper(audio, reply: str) -> tuple:
    """(answer, model), or (None, "") if every model is out of allowance."""
    client = _get_groq_client()
    wav = audio.get_wav_data(convert_rate=16000, convert_width=2)
    for model_name in _groq_models():
        try:
            return client.audio.transcriptions.create(
                file=("speech.wav", wav),
                model=model_name,
                prompt=whisper_prompt(reply),
                # Always told English. Hindi then comes out in Latin letters ("accha suno, aaj mera..."), which is what
                # the commands expect; left to guess, it took unclear English for Greek, Korean and Indonesian.
                language="en",
                temperature=0.0,
                response_format="verbose_json",  # per-segment no_speech_prob / avg_logprob
            ), model_name
        except Exception as e:
            if getattr(e, "status_code", None) != 429:
                raise
            _rest(model_name, e)
    return None, ""


def _his_last_words() -> str:
    return voice_engine.recently_spoken() if time.time() - voice_engine.get_last_spoken_time() < 180 else ""


_left_today = {}            # model -> transcriptions Groq says are left


def _note_allowance(response):
    """Every answer from Groq says how many are left of the hundred a day."""
    if "/audio/transcriptions" in str(response.request.url):
        left = response.headers.get("x-ratelimit-remaining-requests", "")
        if left.isdigit():
            _left_today[next(iter(_groq_models()), "")] = int(left)


class _HeadStart:
    """
    Transcribes what you said as soon as you pause, instead of after the 0.7 s that make sure you have finished: by
    then the text is nearly there. If you were only taking a breath, that transcription is thrown away, so it is
    tried at most twice for one sentence and not at all when the day's allowance is getting low.
    """
    KEEP_BACK = 20

    def __init__(self):
        self.job, self.tries = None, 0

    def __call__(self, pcm: bytes):
        self.job = None
        left = _left_today.get(next(iter(_groq_models()), None))
        if self.tries >= 2 or left is None or left <= self.KEEP_BACK or not _get_groq_client():
            return
        self.tries += 1
        self.job = concurrent.futures.Future()
        threading.Thread(target=self._run, args=(self.job, sr.AudioData(pcm, 16000, 2), _his_last_words()), daemon=True, name="HeadStart").start()

    @staticmethod
    def _run(job, audio, reply):
        try:
            job.set_result(_ask_whisper(audio, reply))
        except Exception as e:
            job.set_exception(e)


def _transcribe_with_groq(audio, known_speech: bool = False, second_opinion: bool = True, head_start=None) -> str:
    """
    Transcription with Groq's Whisper (0.3-0.4 s).
    Supports English, Hindi, and Hinglish with extreme speed and acoustic precision.
    Silence, noise and Whisper hallucinations come back as "".
    """
    global last_groq_error
    last_groq_error = None
    shared.heard_otherwise = []
    client = _get_groq_client()
    if not client:
        last_groq_error = "no client"
        return ""
    rms = _audio_rms(audio)
    if rms < MIN_SPEECH_RMS and not known_speech:
        print(f"[STT] Too quiet to be speech (rms {rms:.0f}); skipped.")
        return ""
    try:
        t0 = time.time()
        reply = _his_last_words()
        hints = names_in(reply)

        resp = None
        if head_start:
            try:
                resp, model_name = head_start.result(timeout=10)
            except Exception as e:
                print(f"[STT] The head start failed ({type(e).__name__}); asking again.")
        if resp is None:
            resp, model_name = _ask_whisper(audio, reply)
        if resp is None:
            last_groq_error = "RateLimitError"
            return ""
        segments, confidence = _confidence(resp)
        text = (resp.text or "").strip()
        if not text:
            return ""
        silence = [s.get("no_speech_prob", 0.0) if isinstance(s, dict) else getattr(s, "no_speech_prob", 0.0) for s in segments]
        nobody = bool(silence) and sum(silence) / len(silence) > NO_SPEECH_PROB_MAX
        nonsense = is_whisper_hallucination(text, segments, rms) or (confidence < -0.4 and only_repeats(text, [*VOCABULARY, *hints]))
        others = []
        if second_opinion and not nobody and confidence < UNSURE_LOGPROB:
            second = _second_reading(audio)
            if second:
                print(f"[STT] Unsure of '{text}' ({confidence:.2f}); Google heard '{second}'")
                if nonsense:
                    text, nonsense = second, False
                elif second.lower() != text.lower().strip(".?! "):
                    others = [second]           # the language model settles it, knowing what is being talked about
        elapsed = round(time.time() - t0, 3)
        if nonsense:
            print(f"[STT] Ignored likely Whisper hallucination: '{text}'")
            return ""
        shared.heard_otherwise = others
        print(f"You (Groq {model_name}, {elapsed}s): {text}")
        return text
    except Exception as e:
        error_type = type(e).__name__
        last_groq_error = error_type
        print(f"[STT Groq {error_type}]: {e}")
        return ""

try:
    mic = sr.Microphone()
except Exception as e:
    print(f"[STT Error] Microphone not found: {e}")
    mic = None


# ── Wake Word Configuration ──
WAKE_WORD = "alfred"
WAKE_SYNONYMS = [
    "alfred", "alford", "elfred", "alpha red", "all fred", "al fred",
    "albert", "elf red", "wake up", "hey alfred",
    "alfie", "alfy", "alfread", "off red", "hal fred",
    "alferd", "aal-fred", "alfred please", "yo alfred",
    "el fred", "all friend", "our friend", "al freid", "el ford",
    "ulfrad", "al fret", "al freed", "halford", "all-fred",
    "suno alfred", "sun alfred", "suno",                          # Indian bilingual wake triggers
    "friday", "hey friday", "fry day", "fri day", "fryday", "suno friday",
    "jarvis", "hey jarvis", "jar vis", "tarvis", "jarwis", "yaarvis", "jharvis", "suno jarvis"
]
# Interrupt-only synonyms: these will stop Alfred mid-speech but do NOT wake him from sleep
INTERRUPT_SYNONYMS = WAKE_SYNONYMS + [
    "buddy", "body", "but he", "but the",  # Common mis-transcriptions of "buddy"
    "stop", "enough", "shut up",           # Emergency interrupt words
]
FOCUS_SYNONYMS = [
    "begin focus mode", "focus mode", "start focus mode",
    "begin protocol omega", "protocol omega", "mega protocol", "omegaprotocol",
]

# Audio config for Vosk
VOSK_RATE = 16000
VOSK_CHUNK = 1600  # 100 ms at 16 kHz
ECHO_TAIL = 0.35   # seconds his voice lingers in the room (and in a Bluetooth link) after he stops
_LONGEST = 25.0    # seconds you may talk in one go
_LEAD_IN = 0.5     # seconds before that which are kept too, if you were already talking


def listen_for_wake_word() -> bool:
    """
    Listens for the wake word using Vosk (offline, noise-resistant).
    Falls back to Google STT if Vosk is unavailable.
    Returns True when the wake word is detected.
    """
    # Choose which wake words to listen for
    if shared.focus_mode_active:
        synonyms = FOCUS_SYNONYMS
        prompt = "[FOCUS MODE - Waiting for 'Focus Mode'...]"
    else:
        synonyms = WAKE_SYNONYMS
        prompt = "[Listening for 'Alfred'...]"

    # ── PRIMARY: Vosk offline detection (noise-resistant) ──
    if _vosk_available and _vosk_model:
        return _vosk_listen_for_wake(synonyms, prompt)

    # ── FALLBACK: Google STT (cloud-based, noise-sensitive) ──
    return _google_listen_for_wake(synonyms, prompt)


# Asked to write down everything, the small offline model turns "Hey Jarvis" into "he died of it": it missed
# 6 of 24 calls. Asked only which of these words it hears, it caught 86 of 87, soft and with noise. The ordinary
# words are there so that other talk has somewhere to go; "[unk]" alone lets most of it pass for a name. Left out
# on purpose: "has", "right", "often", "my", "no". "Has right" is what it makes of "Alfred" when it can.
_NAMES = ("alfred", "jarvis", "friday")
_NAME_GRAMMAR = json.dumps([*_NAMES, *(f"hey {n}" for n in _NAMES), "[unk]", *(
    "a all already alright also and are at because but call can come did do for friend from get give go going good had half "
    "harvest have he her here his house how i in is it just know later like long make me more never not now of off "
    "offered on one or other our over people said see service she so some take than that the their them then "
    "there they this time to travis very was we well were what when where who will with work would yes you your "
    "hello okay yeah thanks bye wait nine night of course red past charge pass").split()])
_NAME_HOLDS = 4             # tenths of a second the model must stay with the name; it changes its mind about other words
_LOOK_BACK = 2.0            # seconds kept, so the name itself is in what gets transcribed
_CHECKS_PER_MINUTE = 8      # most times a minute that a doubtful name is sent off to be checked

_RE_NAME = re.compile(
    r"\b(?:al+[fv]+r?[eiao]*r?[dt]|alford|elfred|alfie|j[ae]+r+[vw]i[sc]e?|javis|tarvis)\b"
    r"|(?:^\W*|[.!?]\s+|\b(?:hey|hi|ok|okay|yo|suno|hello)[\s,]+)fri+day\b(?!\s+(?:is|was|will|night|morning|evening))"  # his name, not the day
    r"|^\W*wake up\b"
    r"|अल्फ्रेड|अलफ्रेड|एल्फ्रेड|जार्विस|जारविस|फ्राइडे", re.IGNORECASE)
_EDGES = " \t\n,.!?;:-।"


# "I need a Jarvis, but a butler": talking about one, not calling him
_RE_NOT_CALLING = re.compile(r"\b(?:an?|the|my|your|his|her|our|this|that|like|about|named|called|of|than|with|and|or|is|was)\s+$", re.IGNORECASE)


def _find_name(transcript: str):
    return next((m for m in _RE_NAME.finditer(transcript) if not _RE_NOT_CALLING.search(transcript[:m.start()])), None)


def after_name(transcript: str):
    """The request that came with his name: what follows it, or what led up to it ("what's the time,
    Alfred?"). "" if there was only the name, None if the name isn't in there."""
    transcript = transcript or ""
    match = _find_name(transcript)
    if not match:
        return None
    rest = transcript[match.end():].lstrip(_EDGES).strip()
    if persona_engine.is_about_him(transcript[match.end():]):
        return transcript[match.start():].strip()       # "Alfred feels dumb": without the name it's about somebody else
    before = transcript[:match.start()].strip(_EDGES)
    return rest or (before if len(before.split()) >= 3 else "")


def _is_authorized_voice(pcm: bytes) -> bool:
    """With SPEAKER_VERIFICATION=true, only the enrolled voice (enroll_voice.py) may wake him."""
    if os.getenv("SPEAKER_VERIFICATION", "false").lower() != "true" or not (_authorized_voice and _vosk_spk_model):
        return True
    rec = KaldiRecognizer(_vosk_model, VOSK_RATE)
    rec.SetSpkModel(_vosk_spk_model)
    rec.AcceptWaveform(pcm)
    voice = json.loads(rec.FinalResult()).get("spk")
    if not voice:
        return True             # too short to tell
    size = (sum(a * a for a in voice) * sum(b * b for b in _authorized_voice)) ** 0.5
    similarity = sum(a * b for a, b in zip(voice, _authorized_voice)) / size if size else 0.0
    print(f"\n[Speaker Verification] Sim: {similarity:.2f}")
    if similarity >= 0.25:      # relaxed, so the user himself is never blocked
        return True
    print("[Wake word rejected] Unauthorized voice detected.")
    voice_engine.speak("Unauthorized user detected. Ignoring command.")
    return False


_checked_at = []
_whisper_checked_at = []


def _may_ask_whisper(now: float) -> bool:
    """At most 3 of these checks in ten minutes, so a noisy room can't use up the day's allowance."""
    _whisper_checked_at[:] = [t for t in _whisper_checked_at if now - t < 600]
    if len(_whisper_checked_at) >= 3:
        return False
    _whisper_checked_at.append(now)
    return True


class _Muted(Exception):
    """The mute button was pressed while he was listening."""


def _unless_muted(read):
    def reading(*a, **kw):
        if shared.alfred_halted:
            raise _Muted
        return read(*a, **kw)
    return reading


# "Unmute" is not a word the offline model knows; "un mute" is
_BACK_GRAMMAR = json.dumps([*(p for n in _NAMES for p in (f"{n} wake up", f"wake up {n}", f"{n} un mute", f"un mute {n}", n)), "un mute your self", "mute your self", "wake up", "[unk]", *(
    "a all already and are at because but call can come did do for from get give go good had he her here his how i in is it just know later like "
    "listen long make me more never not now of off on one or other our out over people said see she so some take than that the their them then there they "
    "this time to very was way we well went were what when where who will with work would yes you your hello okay yeah thanks bye wait music song love mute").split()])
_RE_BACK = re.compile(rf"\b(?:{'|'.join(_NAMES)}) (?:wake up|un mute)\b|\b(?:wake up|un mute) (?:{'|'.join(_NAMES)})\b|\b[uo]n mute your self\b")


def _is_called_back(read, seconds: float = 50.0) -> bool:
    """Both must agree at the end of a short sentence: the model that knows only these words, and the one that writes down
    everything. Alone, the first turned "I need to wake up early tomorrow", in some noise, into "Alfred, wake up"."""
    rec, free = KaldiRecognizer(_vosk_model, VOSK_RATE, _BACK_GRAMMAR), KaldiRecognizer(_vosk_model, VOSK_RATE)
    for _ in range(int(seconds * VOSK_RATE / VOSK_CHUNK)):
        data = read(VOSK_CHUNK)
        if not data:
            return False
        free.AcceptWaveform(data)
        if not rec.AcceptWaveform(data):
            continue
        text = json.loads(rec.Result()).get("text", "").replace("[unk]", " ")
        plainly = json.loads(free.FinalResult()).get("text", "")
        free.Reset()
        if _RE_BACK.search(text) and len(text.split()) <= 6 and len(plainly.split()) <= 6 and ("mute" in text or re.search(r"\bup\b|\bwake", plainly)):
            return True
    return False


def called_while_muted() -> bool:
    """
    Muted, he waits here for "Alfred, wake up" and nothing else. The laptop itself listens for those words; nothing is
    kept, transcribed or sent. False once the button has unmuted him, or after a while, to be called again.
    """
    if not (_vosk_available and _vosk_model):
        time.sleep(0.3)
        return False
    stream = None
    try:
        stream = aec_engine.open_plain_stream()
        if _is_called_back(_unless_unmuted(lambda n: stream.read(n, exception_on_overflow=False))):
            print("[STT] Called back while muted.")
            return True
    except _Muted:
        pass
    except Exception as e:
        print(f"[STT] While muted: {e}")
        time.sleep(1)
    finally:
        if stream:
            stream.close()
    return False


def _unless_unmuted(read):
    def reading(n):
        if not shared.alfred_halted:
            raise _Muted
        return read(n)
    return reading


def _finish_wake(stream, heard: bytes, free_text: str, names=None) -> bool:
    """
    That sounded like his name. Let them finish, so that "Alfred, what's the weather?" works in one breath:
    the request goes into shared.wake_command. False if it wasn't his name after all.

    A name by itself is settled here, at once: the names-only model (`names`, still listening) got 51 of 51
    right, while Whisper, given one lone word, wrote "Alfred." as "L3". With more words it is the reverse.
    """
    import speech_detector
    shared.wake_command = ""
    both_heard_it = any(re.search(rf"\b{n}\b", free_text) for n in _NAMES[:2])
    detector = speech_detector.SpeechDetector()
    spoken = [0]

    name_text = [""]

    def speech(window):
        p = detector(window)
        spoken[0] += p >= speech_detector.START
        return p

    @_unless_muted
    def read(n):
        data = stream.read(n, exception_on_overflow=False)
        if names:
            final = names.AcceptWaveform(data)
            name_text[0] = json.loads(names.Result() if final else names.PartialResult()).get("text" if final else "partial", "") or name_text[0]
        return data

    global _name_level
    size = speech_detector.WINDOW * 2
    before = sum(detector(heard[i:i + size]) >= speech_detector.START for i in range(0, len(heard) - size + 1, size))
    pcm = speech_detector.record_utterance(read, speech, start_timeout=0, pause=0.45, max_seconds=15, before=heard)
    seconds = (before + spoken[0]) * speech_detector.WINDOW / VOSK_RATE
    _name_level = _loudness(pcm)
    if not _is_authorized_voice(pcm):
        return False
    if seconds < 1.0 and name_text[0].removeprefix("hey ") in _NAMES:
        return True
    now = time.time()
    _checked_at[:] = [t for t in _checked_at if now - t < 60]
    if len(_checked_at) >= _CHECKS_PER_MINUTE:
        return both_heard_it
    _checked_at.append(now)
    audio = sr.AudioData(pcm, VOSK_RATE, 2)
    if not both_heard_it:
        # Doubtful, and in a room full of people often wrong. Google settles it: a hundred of these would
        # use up the day's Whisper allowance, which is for what you actually ask.
        doubtful = _transcribe_elsewhere(audio)
        # Google making out nothing at all is not a "no": five times in one morning that is how he missed being
        # called. It is rare enough to ask Whisper, below.
        if (doubtful and after_name(doubtful) is None) or (not doubtful and not _may_ask_whisper(now)):
            print(f"[Wake word rejected] That was '{doubtful}'")
            return False
    transcript = _transcribe_with_groq(audio, known_speech=True, second_opinion=seconds > 1.5)
    if last_groq_error or (not both_heard_it and after_name(transcript) is None):
        transcript = doubtful if not both_heard_it else _transcribe_elsewhere(audio)
    rest = after_name(transcript)
    if rest is None:
        if not transcript:                          # can't check: go by the offline model alone
            return both_heard_it
        print(f"[Wake word rejected] That was '{transcript}'")
        return False
    shared.last_wake_phrase = _find_name(transcript).group(0).lower()      # which of his names; others may come up too
    if len(rest.split()) >= 2:
        shared.wake_command = rest
    return True


def _vosk_listen_for_wake(synonyms: list, prompt: str) -> bool:
    """Waits for his name with the offline model; nothing leaves the laptop until something like it is heard."""
    import collections
    stream = None
    focus = synonyms is FOCUS_SYNONYMS
    try:
        aec_engine.install_playback_hook()
        stream = aec_engine.open_plain_stream()
        free = KaldiRecognizer(_vosk_model, VOSK_RATE)
        names = KaldiRecognizer(_vosk_model, VOSK_RATE, _NAME_GRAMMAR)
        print(f"\n{prompt} (Vosk offline - noise resistant)")

        recent = collections.deque(maxlen=int(_LOOK_BACK * VOSK_RATE / VOSK_CHUNK))
        held = 0

        def start_over():
            nonlocal held
            held = 0
            recent.clear()
            free.Reset()
            names.Reset()

        def hear(rec, data):
            final = rec.AcceptWaveform(data)
            return final, json.loads(rec.Result() if final else rec.PartialResult()).get("text" if final else "partial", "").lower().strip()

        for _ in range(int(50 * VOSK_RATE / VOSK_CHUNK)):       # ~50 seconds, then start afresh
            if shared.alfred_halted:
                return False
            if getattr(shared, "force_wake", False):
                shared.force_wake = False
                shared.wake_command = ""
                print("\n[Awake without his name: recognised, or called back from mute]")
                stream = _hand_over(stream)
                return True

            # Not while he is talking himself, nor until the sound of it has left the room
            if voice_engine.is_speaking() or time.time() - voice_engine.get_last_spoken_time() < ECHO_TAIL:
                time.sleep(0.05)
                stream.flush()
                start_over()
                continue

            data = stream.read(VOSK_CHUNK, exception_on_overflow=False)
            recent.append(data)
            final, text = hear(free, data)
            if final and text:
                print(f"   (Vosk heard: '{text}')", end="\r")
            if focus:
                if any(word in text for word in synonyms) and not voice_engine.is_self_echo(text):
                    shared.last_wake_phrase = text
                    print(f"\n[Wake word detected!] (Vosk: '{text}')")
                    return True
                continue

            name_final, name_text = hear(names, data)
            named = any(n in name_text for n in _NAMES)
            held = held + 1 if named else 0
            if held >= _NAME_HOLDS or (named and name_final) or text.startswith("wake up"):
                called = next((n for n in _NAMES if n in name_text), text)
                if not voice_engine.is_self_echo(text or called):
                    shared.last_wake_phrase = called
                    if _finish_wake(stream, b"".join(recent), text, names):
                        print(f"\n[Wake word detected!] ('{shared.last_wake_phrase}')")
                        stream = _hand_over(stream)
                        return True
                start_over()
            elif name_final:
                held = 0
        return False
    except _Muted:
        return False
    except Exception as e:
        print(f"[STT] Vosk wake error: {e}")
        time.sleep(0.5)
        return False
    finally:
        if stream:
            stream.close()


def _google_listen_for_wake(synonyms: list, prompt: str) -> bool:
    """Fallback: Google STT for wake word detection (less noise-resistant)."""
    if not mic:
        time.sleep(1)
        return False

    with mic as source:
        print(f"\n{prompt} (Google cloud fallback)")
        recognizer.adjust_for_ambient_noise(source, duration=0.1)
        try:
            audio = recognizer.listen(source, timeout=1, phrase_time_limit=3)
            # Use Indian English acoustic model for accurate wake recognition
            text = recognizer.recognize_google(audio, language="en-IN").lower()
            print(f"   (Heard: '{text}')", end="\r")

            if any(word in text for word in synonyms):
                shared.last_wake_phrase = text
                print(f"\n[Wake word detected!]")
                return True


            # (Removed aggressive voice exit from background listener)

        except sr.WaitTimeoutError:
            pass
        except sr.UnknownValueError:
            pass
        except sr.RequestError:
            pass

    return False


_ear = None             # stays open for the whole conversation: what is said while he is thinking isn't lost
_ear_used_at = 0.0


_name_level = 0.0       # how loudly his name was called


def _hand_over(stream):
    """The mic that heard his name becomes the conversation's, so nothing said after it falls in between."""
    global _ear, _ear_used_at
    close_ear()
    _ear, _ear_used_at = stream, time.time()


def _loudness(pcm: bytes) -> float:
    import numpy as np
    x = np.frombuffer(pcm[:len(pcm) // 2 * 2], np.int16).astype(np.float64)
    return float(np.sqrt((x ** 2).mean())) if len(x) else 0.0


def still_talking() -> bool:
    """Whoever called him has gone on to say what they want, so a "Sir?" would only talk over it.
    Someone further off, or the television, is quieter than the voice that called."""
    import speech_detector
    if not _ear or _ear.closed:
        return False
    heard, size = _ear.peek(), speech_detector.WINDOW * 2
    detector = speech_detector.SpeechDetector()
    voice = [w for w in (heard[i:i + size] for i in range(0, len(heard) - size + 1, size)) if detector(w) >= speech_detector.START]
    return len(voice) >= 4 and _loudness(b"".join(voice)) >= _name_level * 0.5


def _open_ear():
    """
    The conversation's mic, and the last moment before he could be listening (b"" if there is none).

    It stays open while he speaks, so an answer that comes quickly is already in it. It is read from where his voice
    has left the room; the half second before that has the end of his last word in it, and is only wanted if you
    were already talking by then.
    """
    global _ear, _ear_used_at
    if _ear is None or _ear.closed or not _ear._hub.alive:
        _ear = aec_engine.open_plain_stream()
        return _ear, b""
    finished = voice_engine.get_last_spoken_time()
    if finished <= _ear_used_at:
        if time.time() - _ear_used_at > 6:
            _ear.flush()
        return _ear, b""
    rate = aec_engine.RATE
    wanted = round((time.time() - (finished + ECHO_TAIL - _LEAD_IN)) * rate)
    missing = max(0, wanted - _ear.keep_last(wanted))
    lead = round(_LEAD_IN * rate) - missing
    return _ear, _ear.read(lead, exception_on_overflow=False) if lead > 0 else b""


def without_his_last_words(text: str) -> str:
    """You began over the end of his sentence, so it is in the recording too: "sir. Sign into my calendar"."""
    his = re.findall(r"[^\W_]+", voice_engine.recently_spoken().lower())
    said = list(re.finditer(r"[^\W_]+", text))
    for n in (3, 2, 1):
        if len(said) <= n or len(his) < n:
            continue
        first, *others = [m.group(0).lower() for m in said[:n]]
        # his first word may be cut in half: "quire" of "require"
        if others == his[len(his) - n + 1:] and (first == his[-n] or (len(first) >= 3 and his[-n].endswith(first))):
            if len(said) - n >= 2 or his[-1] in ("sir", "boss"):
                return text[said[n].start():]
    return text


def close_ear():
    """End of the conversation."""
    global _ear
    if _ear:
        _ear.close()
        _ear = None


def listen_for_command() -> str:
    """What the user says next, once he is awake. "" if nobody spoke or it couldn't be made out."""
    global _ear_used_at
    import speech_detector
    aec_engine.install_playback_hook()
    started = time.time()
    while voice_engine.is_speaking() and time.time() - started < 10:
        time.sleep(0.05)
    early = _HeadStart()
    try:
        ear, lead_in = _open_ear()
        print("\n[Alfred is listening... (English & Hindi enabled)]")
        pcm = speech_detector.record_utterance(
            _unless_muted(lambda n: ear.read(n, exception_on_overflow=False)), speech_detector.SpeechDetector(),
            lead_in=lead_in, start_timeout=15, pause=_PAUSE_SECONDS, give_up=voice_engine.is_speaking, max_seconds=_LONGEST, on_pause=early)
        _ear_used_at = time.time()
    except _Muted:
        close_ear()
        return ""
    except Exception as e:
        print(f"[STT] Listening failed: {e}")
        close_ear()
        time.sleep(0.5)
        return ""
    if pcm is None:
        return ""
    audio = sr.AudioData(pcm, 16000, 2)
    latency_trace.start_turn(_PAUSE_SECONDS)
    voice_engine.get_ready()

    cut_short = len(pcm) >= (_LONGEST - 0.1) * 32000        # he stopped you, not a pause: the head start hasn't all of it
    text = _transcribe_with_groq(audio, known_speech=True, head_start=None if cut_short else early.job)
    if not text and last_groq_error:
        text = _transcribe_elsewhere(audio)
    if text and lead_in and pcm.startswith(lead_in):
        text = without_his_last_words(text)
    if text and voice_engine.is_self_echo(text):
        print(f"[STT] Ignored acoustic self-echo from speakers: '{text}'")
        return ""
    return text


def _transcribe_elsewhere(audio) -> str:
    """Groq can't be reached: Google (Indian English, then Hindi), then the offline model."""
    try:
        for language in dict.fromkeys((os.getenv("STT_PRIMARY_LANGUAGE", "en-IN"), os.getenv("STT_SECONDARY_LANGUAGE", "hi-IN"))):
            try:
                text = recognizer.recognize_google(audio, language=language) if language else ""
            except sr.UnknownValueError:
                continue
            if text:
                print(f"You (Voice [{language}]): {text}")
                return text
        return ""
    except Exception as e:
        print(f"[STT Error] Google STT: {e}")
    if _vosk_available and _vosk_model:
        rec = KaldiRecognizer(_vosk_model, 16000)
        rec.AcceptWaveform(audio.get_raw_data(convert_rate=16000, convert_width=2))
        text = json.loads(rec.FinalResult()).get("text", "").strip()
        if text:
            print(f"You (Voice - Offline Fallback): {text}")
            return text
    return ""
