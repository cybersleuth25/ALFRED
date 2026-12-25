import edge_tts
import edge_voice
import asyncio
import tempfile
import os
import plain_speech
import re
import sys
import ctypes
import time
import threading
import queue as thread_queue
from collections import deque

# TTS_ENGINE / TTS_VOICE are read at import: make sure .env is in place whoever imports us first
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except Exception:
    pass

# Ensure UTF-8 console output on Windows to support Devanagari Hindi characters without crashing
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

print("[Loading Voice Engine (Edge TTS / Kokoro Offline)]")

# ── Voice Configuration ──
# en-GB-RyanNeural: Refined, calm, authoritative British butler voice (classic Alfred)
# en-IN-PrabhatNeural: Modern Indian male voice (optional/custom)
# hi-IN-MadhurNeural: Deep, resonant native Hindi male voice (for pure Devanagari/Hindi speech)
# hi-IN-SwaraNeural: Expressive, warm native Hindi female voice
VOICE = os.getenv("TTS_VOICE", "en-GB-RyanNeural")
RATE = os.getenv("TTS_RATE", "-4%")
PITCH = os.getenv("TTS_PITCH", "-5Hz")

# The mood he answers in, heard as well as said: slower and lower for bad news, a touch brighter for good.
_MOOD_SHIFT = {"sad": (-7, -4), "calm": (0, 0), "happy": (4, 4), "alert": (5, 0)}
_mood = ""


def set_mood(mood: str):
    global _mood
    _mood = (mood or "").lower()


def _prosody() -> dict:
    faster, higher = _MOOD_SHIFT.get(_mood, (0, 0))
    try:
        return {"rate": f"{int(RATE.rstrip('%')) + faster:+d}%", "pitch": f"{int(PITCH[:-2]) + higher:+d}Hz"}
    except ValueError:
        return {"rate": RATE, "pitch": PITCH}


def _resolve_voice_for_text(text: str, base_voice: str) -> str:
    """
    Intelligently select the best neural voice for the given text.
    If text contains Devanagari Hindi characters, switches to a native Hindi neural voice.
    Matches gender of the active voice (female -> Swara, male/neutral -> Madhur).
    """
    has_devanagari = bool(re.search(r'[\u0900-\u097F]', text))
    if not has_devanagari:
        return base_voice

    is_female = any(name in base_voice.lower() for name in ['female', 'neerja', 'emily', 'swara', 'bella', 'friday'])
    hindi_female = os.getenv("TTS_HINDI_VOICE_FEMALE", "hi-IN-SwaraNeural")
    hindi_male = os.getenv("TTS_HINDI_VOICE_MALE", "hi-IN-MadhurNeural")
    return hindi_female if is_female else hindi_male


def set_persona_voice(voice_name: str, rate: str = None, pitch: str = None):
    """Dynamically updates the Edge TTS voice parameters for the active persona."""
    global VOICE, RATE, PITCH, KOKORO_VOICE
    if voice_name:
        VOICE = voice_name
    if rate is not None:
        RATE = rate
    if pitch is not None:
        PITCH = pitch
    # Map Kokoro voices if Kokoro is used
    if any(k in str(voice_name).lower() for k in ['emily', 'friday', 'neerja', 'swara']):
        KOKORO_VOICE = 'af_bella'
    elif any(k in str(voice_name).lower() for k in ['thomas', 'jarvis', 'prabhat', 'madhur']):
        KOKORO_VOICE = 'bm_fable'
    else:
        KOKORO_VOICE = 'bm_george'
    print(f"[Voice Engine] Active voice set to: {VOICE} (rate: {RATE}, pitch: {PITCH})")


# ── Kokoro TTS Configuration ──
KOKORO_AVAILABLE = False
_kokoro_pipeline = None
KOKORO_INIT_ERROR = None  # why Kokoro is unavailable, for /api/health
KOKORO_VOICE = 'bm_george' # British male voice

def _get_kokoro_pipeline():
    global _kokoro_pipeline, KOKORO_AVAILABLE, KOKORO_INIT_ERROR
    if _kokoro_pipeline is not None:
        return _kokoro_pipeline
    try:
        from kokoro import KPipeline
        print("[Voice Engine] Initializing Kokoro Pipeline...")
        _kokoro_pipeline = KPipeline(lang_code='b') # 'b' for British English
        KOKORO_AVAILABLE = True
        return _kokoro_pipeline
    except Exception as e:
        print(f"[Voice Engine] Kokoro unavailable, using Edge TTS: {e}")
        KOKORO_INIT_ERROR = str(e)
        KOKORO_AVAILABLE = False
        return None

try:
    if os.getenv("TTS_ENGINE", "auto").strip().lower() == "edge":
        raise RuntimeError("not loaded: TTS_ENGINE=edge")
    import kokoro
    import soundfile as sf
    KOKORO_AVAILABLE = True
except Exception as e:
    KOKORO_INIT_ERROR = str(e)
    KOKORO_AVAILABLE = False


# ── Audio Cache System ──
AUDIO_CACHE_DIR = os.path.join(os.path.dirname(__file__), "Alfred_Workspace", "audio_cache")
os.makedirs(AUDIO_CACHE_DIR, exist_ok=True)

# Kokoro on CPU costs ~0.75 s per clip plus ~13 ms per character, so a 100-character
# opening sentence keeps you waiting ~2 s. Speaking the first clause on its own
# ("Certainly, sir.") gets audio out in under a second while the rest synthesises.
_RE_FIRST_CLAUSE = re.compile(r"[,;:](?=\s)|\s[-–—]\s")
_RE_CLAUSE_WORD = re.compile(r"\s(?:and|but|because|which|while|so|when|although|unless)\s", re.IGNORECASE)
FIRST_CLAUSE_MIN_TEXT = 36

# Which engine speaks. "auto": Kokoro (offline) when installed, else Edge. "edge": always
# Microsoft Edge neural voices (TTS_VOICE) - needs internet, but on a CPU-only machine it returns
# a whole sentence in ~1.2 s where Kokoro needs 2-3 s. "kokoro": same as auto.
TTS_ENGINE = os.getenv("TTS_ENGINE", "auto").strip().lower()
try:
    KOKORO_SPEED = float(os.getenv("TTS_KOKORO_SPEED", "0.9"))
except ValueError:
    KOKORO_SPEED = 0.9

EDGE_HEDGE = os.getenv("TTS_EDGE_HEDGE", "true").strip().lower() in ("1", "true", "yes", "on")
_kokoro_lock = threading.Lock()   # one synthesis at a time: boot warm-up, pre-rendering and live speech share the model
HEDGE_AFTER = 0.7
WARM_LINE = os.getenv("TTS_WARM_LINE", "true").strip().lower() in ("1", "true", "yes", "on")     # see edge_voice


def get_ready():
    """You have just stopped speaking, so he is about to."""
    if WARM_LINE and TTS_ENGINE != "kokoro":
        edge_voice.get_ready()


_RE_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_PARTIAL = ".partial"             # marks a cache folder whose clips are still being written


def _kokoro_for(text: str) -> bool:
    """Kokoro speaks this text? (It has no Hindi voice loaded; Devanagari always goes to Edge.)"""
    return TTS_ENGINE != "edge" and KOKORO_AVAILABLE and not _RE_DEVANAGARI.search(text)


def _voice_key(text: str) -> str:
    return KOKORO_VOICE if _kokoro_for(text) else _resolve_voice_for_text(text, VOICE)


def _cached_clips(cache_path: str) -> list:
    """Clips of a finished synthesis, in order. A folder left half-written (speech was cut off
    mid-synthesis) is emptied instead: replaying it would silently drop the end of the sentence
    every time that text came up again."""
    try:
        names = os.listdir(cache_path)
    except OSError:
        return []
    if _PARTIAL in names:
        for n in names:
            try:
                os.remove(os.path.join(cache_path, n))
            except OSError:
                pass
        return []
    return [os.path.join(cache_path, n) for n in sorted(names) if n.endswith((".wav", ".mp3"))]


def _begin_cache(cache_path: str):
    os.makedirs(cache_path, exist_ok=True)
    open(os.path.join(cache_path, _PARTIAL), "w").close()


def _finish_cache(cache_path: str):
    try:
        os.remove(os.path.join(cache_path, _PARTIAL))
    except OSError:
        pass


def _kokoro_clips(text: str, cache_path: str, index: int) -> list:
    """Blocking Kokoro synthesis of one chunk into cache_path. Run it in a worker thread."""
    pipeline = _get_kokoro_pipeline()
    if pipeline is None:
        raise RuntimeError("Kokoro pipeline unavailable")
    paths = []
    with _kokoro_lock:
        for j, (_gs, _ps, audio) in enumerate(pipeline(text, voice=KOKORO_VOICE, speed=KOKORO_SPEED)):
            if _stop_flag.is_set():
                break
            if audio is not None:
                path = os.path.join(cache_path, f"{index:03d}_{j:03d}.wav")
                sf.write(path, audio, 24000)
                paths.append(path)
    return paths


async def _edge_clip(text: str, path: str) -> bool:
    voice = _resolve_voice_for_text(text, VOICE)
    if WARM_LINE:
        try:
            audio = await edge_voice.clip(text, voice, **_prosody())
            with open(path, "wb") as f:
                f.write(audio)
            return True
        except Exception as e:
            print(f"[Voice] The open line failed ({type(e).__name__}); using a new one.")
    for attempt in range(3):
        try:
            await edge_tts.Communicate(text, voice, **_prosody()).save(path)
            if os.path.exists(path) and os.path.getsize(path) >= 100:
                return True
        except Exception as e:
            if attempt == 2:
                print(f"[Voice Error] Edge TTS failed ({voice}): {e}")
            await asyncio.sleep(0.2)
    return False


async def _edge_clip_hedged(text: str, path: str) -> bool:
    """
    The opening clip of a reply. If it hasn't come within HEDGE_AFTER it is asked for a second time, and whichever
    lands first is used: about one request in eight takes a second or two longer than the rest, and that is the
    silence you notice. Later clips are made while he is already talking, where a slow one costs nothing.
    """
    parts, pending, winner = {}, set(), None
    for tag in ("a", "b"):
        part = f"{path}.{tag}.part"
        task = asyncio.create_task(_edge_clip(text, part))
        parts[task] = part
        pending.add(task)
        deadline = time.monotonic() + HEDGE_AFTER if tag == "a" else None
        while pending and winner is None:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            done, pending = await asyncio.wait(pending, timeout=left, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and task.exception() is None and task.result():
                    winner = parts[task]
                    break
            if not done:
                break       # too slow: ask again
        if winner:
            break
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    ok = False
    if winner:
        try:
            os.replace(winner, path)
            ok = True
        except OSError:
            pass
    for part in parts.values():
        try:
            os.remove(part)
        except OSError:
            pass
    return ok


async def _synthesize_chunk(text: str, cache_path: str, index: int, emit, opening: bool = False) -> bool:
    """
    Turn one chunk of text into audio clip(s) in cache_path and hand each to emit(path).

    Kokoro runs in a worker thread. It used to run on the event loop itself, which froze the
    player for the whole synthesis: nothing could start playing, and "stop" or "pause" went
    unnoticed, until the model came back.
    """
    if _kokoro_for(text):
        try:
            for path in await asyncio.to_thread(_kokoro_clips, text, cache_path, index):
                await emit(path)
            return True
        except Exception as e:
            print(f"[Voice Error] Kokoro failed, falling back to Edge TTS: {e}")
    path = os.path.join(cache_path, f"{index:03d}.mp3")
    if await (_edge_clip_hedged(text, path) if opening and EDGE_HEDGE else _edge_clip(text, path)):
        await emit(path)
        return True
    return False


def _split_for_speech(text: str) -> list:
    chunks = [c.strip() for c in re.split(r'(?<=[.!?\n])\s+', text) if c.strip()] or [text]
    chunks[0:1] = _split_first_clause(chunks[0])  # get the first audio out sooner
    return chunks


async def _produce_clips(text: str, emit):
    """Synthesise `text` sentence by sentence, emitting each clip as soon as it exists."""
    cache_path = _stream_cache_dir(_voice_key(text), text)
    cached = _cached_clips(cache_path)
    if cached:
        for path in cached:
            if _stop_flag.is_set():
                break
            await emit(path)
        return
    _begin_cache(cache_path)
    complete = True
    for i, chunk in enumerate(_split_for_speech(text)):
        if _stop_flag.is_set():
            complete = False
            break
        complete = await _synthesize_chunk(chunk, cache_path, i, emit, opening=(i == 0)) and complete
    if complete and not _stop_flag.is_set():
        _finish_cache(cache_path)


def prepare(text: str) -> bool:
    """
    Synthesise `text` ahead of time so a later speak(text) starts instantly (used for the
    first-wake briefing, which is known minutes before it is spoken). Plays nothing.
    """
    clean = _sanitize_for_tts(text or "")
    if not clean:
        return False

    async def _quiet(_path):
        return None

    try:
        asyncio.run(_produce_clips(clean, _quiet))
        return True
    except Exception as e:
        print(f"[Voice Engine] Could not pre-render speech: {e}")
        return False


def prune_audio_cache(max_age_days: float = 10.0) -> int:
    """Every sentence Alfred has ever said is kept as audio; drop the ones not made recently."""
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    try:
        entries = list(os.scandir(AUDIO_CACHE_DIR))
    except OSError:
        return 0
    for entry in entries:
        try:
            if not entry.is_dir() or entry.stat().st_mtime > cutoff:
                continue
            for f in os.scandir(entry.path):
                os.remove(f.path)
            os.rmdir(entry.path)
            removed += 1
        except OSError:
            continue
    if removed:
        print(f"[Voice Engine] Cleared {removed} old audio cache entries.")
    return removed


def _split_first_clause(text: str) -> list:
    if len(text) < FIRST_CLAUSE_MIN_TEXT:
        return [text]
    for m in _RE_FIRST_CLAUSE.finditer(text):
        head, tail = text[: m.end()].strip(), text[m.end():].strip()
        if 8 <= len(head) <= 60 and len(head.split()) >= 2 and len(tail) >= 12:
            return [head, tail]
        if m.start() > 60:
            break
    # No punctuation early on: a long opening sentence would still take 2-3 s to synthesise.
    # Break before a conjunction instead, where a speaker would breathe anyway.
    if len(text) >= 64:
        for m in _RE_CLAUSE_WORD.finditer(text):
            if m.start() > 60:
                break
            head, tail = text[: m.start()].strip(), text[m.start():].strip()
            if len(head) >= 12 and len(tail) >= 20:
                return [head, tail]
    return [text]


# Lines Alfred says often enough that they should never wait on synthesis
WARM_PHRASES = ("One moment, {h}.", "Certainly, {h}.", "Of course, {h}.", "Right away, {h}.", "Very good, {h}.")

# What he says when you call his name. Kept to a word or two: it is spoken before he starts
# listening, so every extra word is time you spend waiting to give your command.
WAKE_ACKS = {
    "alfred": ("Sir?", "Yes, sir?", "I'm here, sir.", "Go on, sir.", "What is it, sir?", "I'm listening, sir.", "Right here, sir.", "Mm? Yes, sir."),
    "jarvis": ("Sir?", "Yes, sir?", "Go ahead, sir.", "For you, sir, always.", "Listening, sir.", "Right here, sir."),
    "friday": ("Yeah, boss?", "I'm here, boss.", "What do you need, boss?", "Go for it, boss.", "What's up, boss?"),
}


_last_acks = deque(maxlen=4)


def wake_ack(persona_name: str) -> str:
    """Never one of the last four."""
    import random
    every = WAKE_ACKS.get((persona_name or "").lower(), WAKE_ACKS["alfred"])
    _last_acks.append(random.choice([a for a in every if a not in _last_acks] or every))
    return _last_acks[-1]


def _stream_cache_dir(voice_key: str, text: str) -> str:
    import hashlib
    return os.path.join(AUDIO_CACHE_DIR, hashlib.md5(f"{voice_key}_{_prosody()['rate']}_{_prosody()['pitch']}_{text}".encode("utf-8")).hexdigest())


def warm_phrase_cache(honorifics=("sir", "boss"), persona_name: str = "alfred"):
    """Pre-render the lines said most often (fillers and the wake acknowledgement) in the active
    voice, with whichever engine is in use, so they play the instant they are needed.
    Run in a background thread at boot."""
    prune_audio_cache()
    texts = [t.format(h=h) for h in honorifics for t in WARM_PHRASES]
    texts += list(WAKE_ACKS.get((persona_name or "").lower(), WAKE_ACKS["alfred"]))
    made = 0
    for text in texts:
        clean = _sanitize_for_tts(text)
        if _cached_clips(_stream_cache_dir(_voice_key(clean), clean)):
            continue
        if is_speaking():
            break  # he's needed now; the rest are rendered the first time they're said
        if prepare(clean):
            made += 1
    if made:
        print(f"[Voice Engine] Pre-rendered {made} common phrases.")

# ── Interrupt & Pause System ──
_stop_flag = threading.Event()
_pause_flag = threading.Event()
_is_speaking = threading.Event()
_last_spoken_time = 0.0
_last_spoken_text = ""

# ── Playback reference hook (for acoustic echo handling in aec_engine) ──
# Listeners get (audio_path, time.time()) when a clip starts playing and
# (None, time.time()) when it stops, so they can line mic audio up with what we play.
_playback_listeners = []

def add_playback_listener(fn):
    if fn not in _playback_listeners:
        _playback_listeners.append(fn)

def _notify_playback(path):
    now = time.time()
    for fn in list(_playback_listeners):
        try:
            fn(path, now)
        except Exception:
            pass

def _sanitize_for_tts(text: str) -> str:
    """Strip problematic characters for TTS while preserving Latin and Devanagari Hindi characters."""
    text = plain_speech.without_code(text)
    # Fix garbled UTF-8 degree symbols and arrows
    text = text.replace("Â°", "°").replace("â", "→")
    # Replace degree symbol with word for clean speech
    text = text.replace("°C", " degrees Celsius").replace("°F", " degrees Fahrenheit").replace("°", " degrees")
    # Strip non-printable control characters, but PRESERVE Devanagari (\u0900-\u097F), Latin, numbers, and punctuation
    text = re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]', '', text)
    # A scrap of code inside a sentence: its words, without the punctuation nobody would say
    text = re.sub(r'`([^`\n]+)`', lambda m: re.sub(r'[:;{}<>=()\[\]"$|\\/-]+', ' ', m.group(1)), text)
    # Strip markdown symbols (*, **, #, `, ~)
    text = re.sub(r'[*#`~_]', '', text)
    # Remove [MOOD: xxx] tags
    text = re.sub(r'\[MOOD:\s*\w+\]', '', text, flags=re.IGNORECASE)
    # Collapse extra whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    return text

AFTER_LAST_SOUND = 0.15     # seconds a clip is left running after its last audible sound


def _sound_length(path: str) -> float:
    """Seconds until the clip's last audible sound. Edge's clips go on for 0.9 s of silence after it: to you he has
    finished, but he was still "speaking", and the first words of a prompt answer went unheard."""
    try:
        import numpy as np
        import soundfile as sf
        pcm, rate = sf.read(path, dtype="float32", always_2d=True)
        level = np.abs(pcm).max(axis=1)
        return float(np.nonzero(level > max(0.004, level.max() * 0.02))[0][-1]) / rate
    except Exception:
        return float("inf")     # can't tell: play all of it


async def _play_out(mci, buf, path: str):
    """Wait for the clip that is playing: until its last sound, or until he is stopped."""
    mci('set alfred_audio time format milliseconds', None, 0, 0)
    started = time.time()
    ends = await asyncio.to_thread(_sound_length, path) + AFTER_LAST_SOUND
    while not _stop_flag.is_set():
        if _pause_flag.is_set():
            mci('pause alfred_audio', None, 0, 0)
            paused = time.time()
            while _pause_flag.is_set() and not _stop_flag.is_set():
                await asyncio.sleep(0.1)
            started += time.time() - paused
            if not _stop_flag.is_set():
                mci('resume alfred_audio', None, 0, 0)
        mci('status alfred_audio mode', buf, 128, 0)
        if buf.value.strip().lower() != 'playing':
            break
        mci('status alfred_audio position', buf, 128, 0)
        # The clock as well: for the first second Windows gives a position that is far ahead of the sound
        if time.time() - started >= ends and buf.value.strip().isdigit() and int(buf.value) >= ends * 1000:
            break
        await asyncio.sleep(0.03)


async def _speak_async(text: str):
    """Generate speech using Edge TTS and play it (interruptible)."""
    mci = ctypes.windll.winmm.mciSendStringW
    queue = asyncio.Queue()

    async def producer():
        try:
            await _produce_clips(text, queue.put)
        finally:
            await queue.put(None)  # always release the player, even if synthesis blew up

    async def consumer():
        import ctypes
        from ctypes import wintypes
        _GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
        _GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        _GetShortPathNameW.restype = wintypes.DWORD

        def get_short_path(long_name):
            output_buf_size = 0
            while True:
                output_buf = ctypes.create_unicode_buffer(output_buf_size)
                needed = _GetShortPathNameW(long_name, output_buf, output_buf_size)
                if output_buf_size >= needed:
                    return output_buf.value
                else:
                    output_buf_size = needed

        while True:
            if _stop_flag.is_set(): break
            tmp_path = await queue.get()
            if tmp_path is None: break
            
            short_tmp_path = get_short_path(tmp_path)
            
            mci('close alfred_audio', None, 0, 0)
            audio_type = "waveaudio" if short_tmp_path.lower().endswith(".wav") else "mpegvideo"
            if mci(f'open "{short_tmp_path}" type {audio_type} alias alfred_audio', None, 0, 0) != 0:
                continue
                
            mci('play alfred_audio', None, 0, 0)
            _notify_playback(tmp_path)
            _is_speaking.set()
            
            buf = ctypes.create_unicode_buffer(128)
            await _play_out(mci, buf, tmp_path)
                
            mci('close alfred_audio', None, 0, 0)
            _notify_playback(None)
            
    await asyncio.gather(producer(), consumer())
    global _last_spoken_time
    _last_spoken_time = time.time()
    _is_speaking.clear()

def _muted() -> bool:
    import shared
    return bool(getattr(shared, "alfred_halted", False))


def speak(text: str):
    """Generates audio from text using Microsoft Edge Neural TTS with Full-Duplex Barge-In support."""
    if _muted():
        return
    try:
        _stop_flag.clear()
        _pause_flag.clear()
        clean_text = _sanitize_for_tts(text)
        if not clean_text:
            return
        _note_spoken(clean_text)
        try:
            print(f"[Voice] Speaking ({VOICE}): {clean_text[:80]}...")
        except Exception:
            print(f"[Voice] Speaking ({VOICE}): [multilingual speech]...")
        
        # Activate full-duplex voice interruption monitor
        try:
            import barge_in_engine
            barge_in_engine.start_monitoring()
        except Exception:
            pass

        asyncio.run(_speak_async(clean_text))
    except Exception as e:
        _is_speaking.clear()
        print(f"[Voice Error]: {e}")
    finally:
        try:
            import barge_in_engine
            barge_in_engine.stop_monitoring()
        except Exception:
            pass


async def synthesize_to_file_async(text: str, output_path: str, voice: str = None) -> str:
    """
    Synthesizes speech directly into an audio file (e.g. mp3/ogg) asynchronously.
    Used for Telegram voice note replies, audio clips, and remote alerts.
    """
    clean_text = _sanitize_for_tts(text)
    if not clean_text:
        clean_text = "Task completed, sir."
    selected_voice = voice or _resolve_voice_for_text(clean_text, VOICE)
    communicate = edge_tts.Communicate(clean_text, selected_voice, **_prosody())
    await communicate.save(output_path)
    return output_path


def synthesize_to_file(text: str, output_path: str = None, voice: str = None) -> str:
    """Synchronous helper for synthesize_to_file_async."""
    if output_path is None:
        fd, output_path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
    asyncio.run(synthesize_to_file_async(text, output_path, voice))
    return output_path


# ── Streaming TTS: accepts a queue of sentences and speaks them with true overlap ──

def speak_streamed(sentence_queue: thread_queue.Queue, first_chunk: str = None):
    """
    Streaming TTS pipeline: pulls sentences from a thread-safe queue, 
    generates audio for each in real-time, and plays them back with overlap
    between generation and playback. Much faster than calling speak() per sentence.
    
    Args:
        sentence_queue: Queue of sentence strings (None = EOF marker)
        first_chunk: Optional first sentence to speak immediately (already pulled from queue)
    """
    if _muted():
        return
    try:
        _stop_flag.clear()
        _pause_flag.clear()
        # Track the first chunk immediately so is_self_echo() can detect
        # speaker audio leaking into the mic during streamed LLM responses
        if first_chunk:
            _note_spoken(first_chunk)
        try:
            import barge_in_engine
            barge_in_engine.start_monitoring()
        except Exception:
            pass
        asyncio.run(_speak_streamed_async(sentence_queue, first_chunk))
    except Exception as e:
        _is_speaking.clear()
        print(f"[Voice Streaming Error]: {e}")
    finally:
        set_mood("")        # the next thing he says is a new matter
        try:
            import barge_in_engine
            barge_in_engine.stop_monitoring()
        except Exception:
            pass


async def _speak_streamed_async(sentence_queue: thread_queue.Queue, first_chunk: str = None):
    """Async streaming pipeline: producer generates audio, consumer plays it — true overlap."""
    import hashlib
    
    mci = ctypes.windll.winmm.mciSendStringW
    audio_queue = asyncio.Queue()  # internal queue of audio file paths
    clip_text = {}                 # clip path -> the sentence it speaks, for the on-screen caption
    shown = [None]

    def show_caption(path):
        """The screen shows the sentence being spoken, switching as each one starts playing
        (the model finishes writing long before he finishes talking)."""
        text = clip_text.get(path)
        if not text or text == shown[0]:
            return
        shown[0] = text
        try:
            import shared
            shared.push_caption(text)
        except Exception:
            pass
    
    async def producer():
        """Pull sentences from the thread queue, generate TTS, push audio paths."""
        chunk = first_chunk
        chunk_index = 0
        held_tail = None  # rest of the first sentence, spoken right after its opening clause

        while chunk is not None:
            if _stop_flag.is_set():
                break

            clean = _sanitize_for_tts(chunk)
            if chunk_index == 0:
                parts = _split_first_clause(clean)
                if len(parts) == 2:
                    clean, held_tail = parts
            if not clean.strip():
                # Get next sentence
                chunk = await asyncio.to_thread(sentence_queue.get)
                continue
            
            # One cache folder per sentence (Hindi sentences resolve to their own voice)
            cache_path = _stream_cache_dir(_voice_key(clean), clean)
            async def emit(path, _text=clean):
                clip_text[path] = _text
                await audio_queue.put(path)

            cached_files = _cached_clips(cache_path)
            if cached_files:
                for f in cached_files:
                    if _stop_flag.is_set(): break
                    await emit(f)
            else:
                _begin_cache(cache_path)
                if await _synthesize_chunk(clean, cache_path, 0, emit, opening=(chunk_index == 0)) and not _stop_flag.is_set():
                    _finish_cache(cache_path)

            chunk_index += 1
            if held_tail:
                chunk, held_tail = held_tail, None
                continue
            # Get next sentence from the thread-safe queue (blocking, wrapped for async)
            chunk = await asyncio.to_thread(sentence_queue.get)
            # Keep _last_spoken_text current so is_self_echo detects the latest sentence
            if chunk is not None:
                _note_spoken(chunk)
        
        await audio_queue.put(None)  # Signal EOF to consumer
    
    async def consumer():
        """Play audio files as they arrive from the producer."""
        from ctypes import wintypes
        _GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
        _GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        _GetShortPathNameW.restype = wintypes.DWORD

        def get_short_path(long_name):
            output_buf_size = 0
            while True:
                output_buf = ctypes.create_unicode_buffer(output_buf_size)
                needed = _GetShortPathNameW(long_name, output_buf, output_buf_size)
                if output_buf_size >= needed:
                    return output_buf.value
                else:
                    output_buf_size = needed

        while True:
            if _stop_flag.is_set(): break
            tmp_path = await audio_queue.get()
            if tmp_path is None: break
            
            short_tmp_path = get_short_path(tmp_path)
            
            mci('close alfred_audio', None, 0, 0)
            audio_type = "waveaudio" if short_tmp_path.lower().endswith(".wav") else "mpegvideo"
            if mci(f'open "{short_tmp_path}" type {audio_type} alias alfred_audio', None, 0, 0) != 0:
                continue
            
            mci('play alfred_audio', None, 0, 0)
            _notify_playback(tmp_path)
            _is_speaking.set()
            show_caption(tmp_path)
            
            buf = ctypes.create_unicode_buffer(128)
            await _play_out(mci, buf, tmp_path)
            
            mci('close alfred_audio', None, 0, 0)
            _notify_playback(None)
    
    await asyncio.gather(producer(), consumer())
    global _last_spoken_time
    _last_spoken_time = time.time()
    _is_speaking.clear()


def stop_speaking():
    """Immediately stops Alfred mid-sentence."""
    if _is_speaking.is_set():
        _stop_flag.set()

def is_speaking() -> bool:
    """Check if Alfred is currently speaking."""
    return _is_speaking.is_set()

def get_last_spoken_time() -> float:
    """Returns timestamp when speech playback last stopped."""
    return _last_spoken_time

def recently_spoken() -> str:
    """His last few sentences."""
    return " ".join(_recent_spoken) or _last_spoken_text

def get_last_spoken_text() -> str:
    """Returns the text Alfred last spoke."""
    return _last_spoken_text

_recent_spoken = deque(maxlen=4)  # last few sentences, since Whisper may catch an earlier one
_ECHO_STOPWORDS = frozenset(
    "a an the i you he she it we they me my your our is are was were be been am do does did to of in on at "
    "for with and or but so if then that this these those there here what which who how sir boss just now "
    "yes no ok okay please can could would will shall".split()
)


def _note_spoken(text: str):
    global _last_spoken_text
    _last_spoken_text = text
    _recent_spoken.append(text)


def _echo_words(text: str) -> list:
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def is_self_echo(text: str) -> bool:
    """
    True when a transcript is Alfred's own voice picked up by the microphone.

    While he is talking (and for 1.5 s after), the mic really is full of his voice, so a
    broad rule applies: whole-word containment or half the words shared. After that,
    only a faithful replay counts (a run of 3+ of his words in order, or nearly all the
    meaningful words). The old broad rule ran for 8 s and swallowed real replies:
    "yes book it" after "Shall I book it for you?", or "no" (it matched inside "know").
    """
    if not text or not text.strip():
        return False
    speaking = _is_speaking.is_set()
    since = time.time() - _last_spoken_time
    if not speaking and since > 8.0:
        return False
    w_in = _echo_words(text)
    w_sp = _echo_words(" ".join(_recent_spoken) or _last_spoken_text)
    if not w_in or not w_sp:
        return False
    padded_in, padded_sp = f" {' '.join(w_in)} ", f" {' '.join(w_sp)} "
    spoken_set = set(w_sp)

    if speaking or since < 1.5:
        if padded_in in padded_sp:
            return True
        return len(w_in) >= 2 and sum(w in spoken_set for w in w_in) / len(w_in) >= 0.5

    if len(w_in) >= 3 and padded_in in padded_sp:
        return True
    content = [w for w in w_in if w not in _ECHO_STOPWORDS]
    return len(content) >= 4 and sum(w in spoken_set for w in content) / len(content) >= 0.8


def pause_speaking():
    """Pause Alfred's speech (can be resumed)."""
    if _is_speaking.is_set() and not _pause_flag.is_set():
        _pause_flag.set()
        print("[Voice] Speech paused.")

def resume_speaking():
    """Resume Alfred's speech after pause."""
    if _pause_flag.is_set():
        _pause_flag.clear()
        print("[Voice] Speech resumed.")

def is_paused() -> bool:
    """Check if Alfred's speech is currently paused."""
    return _pause_flag.is_set()

def toggle_pause():
    """Toggle pause/resume. Returns new paused state."""
    if _pause_flag.is_set():
        resume_speaking()
        return False
    elif _is_speaking.is_set():
        pause_speaking()
        return True
    return False

