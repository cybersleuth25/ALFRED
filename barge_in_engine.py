"""
Full-Duplex Barge-In Engine for JARVIS / ALFRED.
================================================
Monitors microphone input concurrently while Alfred is speaking.
If the user speaks or utters an interrupt keyword (e.g., "stop", "wait", "ruko",
"jarvis", "alfred", "hold on", "chup"), speech playback is stopped in <50ms,
allowing natural, fluid, full-duplex conversational flow.
"""

import collections
import re
import threading
import time
import json
import math
import struct
import os
import sys

# Ensure parent directory is in path
sys.path.append(os.path.join(os.path.dirname(__file__)))

# ── Interruption Trigger Registry ──
INTERRUPT_KEYWORDS = {
    # English commands
    "stop", "wait", "hold on", "quiet", "shut up", "cancel", "halt",
    "enough", "nevermind", "never mind", "excuse me",
    # Wake words (calling Alfred while he speaks redirects him immediately)
    "alfred", "alford", "jarvis", "tarvis", "friday", "fryday", "hey",
    # Hindi & Hinglish commands
    "ruko", "ruk jao", "chup", "chup raho", "chup ho jao", "ek second",
    "bas", "bas karo", "suno", "arre suno", "shh", "aaram se", "thehro"
}

# Saying one of these while Alfred talks freezes the sentence (and everything else he'd do);
# saying a resume word while it is frozen carries on from the same spot.
PAUSE_WORDS = ("pause", "pause speaking", "pause alfred", "pause please", "ek minute ruko")
RESUME_WORDS = ("resume", "continue", "carry on", "go on", "keep going", "go ahead", "unpause", "chalu karo")


def pause_resume_intent(text: str, paused: bool):
    """'pause' while speaking, 'resume' while paused, else None. Whole-word match so 'paused' != 'pause'."""
    import re
    text = (text or "").lower()
    words = PAUSE_WORDS if not paused else RESUME_WORDS
    for w in words:
        if re.search(rf"\b{re.escape(w)}\b", text):
            return "resume" if paused else "pause"
    return None


# "speech": simply talking over him stops him, and what you said becomes the next command.
# "keywords": only stop words / his name / a raised voice interrupt (the old behaviour).
SPEECH_BARGE_IN = os.getenv("BARGE_IN_MODE", "speech").strip().lower() != "keywords"
SPEECH_MIN_WORDS = 3          # recognised words before plain speech counts as an interruption
END_OF_TURN_FRAMES = 8        # 0.8 s of quiet ends what you were saying
MAX_CAPTURE_SECONDS = 12.0

_capture_done = threading.Event()   # clear while the rest of an interrupting sentence is being recorded
_capture_done.set()
_generation = 0                     # bumped per monitor, so an old capture gives way to new speech

_monitor_thread = None
_stop_monitoring_flag = threading.Event()
_interrupted_event = threading.Event()
_last_interruption_phrase = ""
_lock = threading.Lock()

# Vosk offline recognizer reference (borrowed from stt_engine if available)
_vosk_model = None

def _get_vosk_model():
    global _vosk_model
    if _vosk_model is None:
        try:
            import stt_engine
            if getattr(stt_engine, '_vosk_available', False) and getattr(stt_engine, '_vosk_model', None):
                _vosk_model = stt_engine._vosk_model
        except Exception:
            pass
    return _vosk_model


def _calculate_rms(audio_chunk: bytes) -> float:
    """Calculates Root Mean Square (RMS) amplitude of PCM audio chunk."""
    count = len(audio_chunk) // 2
    if count == 0:
        return 0.0
    shorts = struct.unpack(f"{count}h", audio_chunk)
    sum_squares = sum(s * s for s in shorts)
    return math.sqrt(sum_squares / count)


_FRAME = 1600  # 100 ms at 16 kHz
_ECHO_WINDOW_S = 1.5
_MAX_ECHO_LAG = 8000  # 0.5 s speaker->mic delay budget (MCI start-up, Bluetooth)


def _open_mic():
    """Echo-cancelled shared mic when available, else a private PyAudio stream."""
    import aec_engine
    if aec_engine.aec_enabled():
        aec_engine.install_playback_hook()
        return aec_engine.open_stream(), None
    import pyaudio
    pa = pyaudio.PyAudio()
    return pa.open(format=pyaudio.paInt16, channels=1, rate=16000, input=True, frames_per_buffer=_FRAME), pa


def _barge_in_worker():
    """Background thread that actively listens to the mic during speech playback."""
    import voice_engine
    import aec_engine

    pa = None
    stream = None
    try:
        stream, pa = _open_mic()

        model = _get_vosk_model()
        rec = None
        if model:
            from vosk import KaldiRecognizer
            rec = KaldiRecognizer(model, 16000)
            rec.SetWords(False)

        gate = aec_engine.InterruptGate()
        recent = []                   # (end_time, bytes) for the echo-correlation fallback
        consecutive_voice_frames = 0
        started = False
        my_generation = _generation
        heard = collections.deque(maxlen=20)   # last 2 s of mic: the start of whatever you said over him
        vosk_text = ""

        def is_own_echo() -> bool:
            """Plain-mic fallback: does the last ~1.5 s of mic follow what we just played?"""
            if not recent:
                return False
            import numpy as np
            mic = np.frombuffer(b"".join(d for _, d in recent), dtype=np.int16)
            t0 = recent[-1][0] - len(mic) / 16000
            lag_s = _MAX_ECHO_LAG / 16000
            ref = aec_engine.playback_reference.segment(t0 - lag_s, len(mic) / 16000 + lag_s)
            # ref[lag] lines up with mic[0] for a speaker->mic delay of (max_lag - lag)
            return aec_engine.is_echo(mic, ref, max_lag=_MAX_ECHO_LAG)

        def set_paused(paused: bool):
            """Pause/resume Alfred's sentence and tell the UI. Not an interruption: playback continues later."""
            if paused:
                voice_engine.pause_speaking()
            else:
                voice_engine.resume_speaking()
            try:
                import shared
                shared.push_pause_state(voice_engine.is_paused())
            except Exception:
                pass
            if rec:
                rec.Reset()  # the pause/resume word must not linger in the next partial
            print(f"\n[Barge-In] {'⏸ Paused' if paused else '▶ Resumed'} by voice.")

        def interrupt(phrase, why):
            global _last_interruption_phrase
            if voice_engine.is_paused():  # a stopped sentence is no longer "paused"
                try:
                    import shared
                    shared.push_pause_state(False)
                except Exception:
                    pass
            _last_interruption_phrase = phrase
            _capture_done.clear()       # readers of the phrase wait until you've finished your sentence
            _interrupted_event.set()
            print(f"\n[Barge-In] 🛑 {why} -> Stopping speech immediately.")
            voice_engine.stop_speaking()

        def finish_utterance(heard_so_far: str) -> str:
            """He has stopped; keep recording until you stop too, then transcribe all of it.
            Vosk's partial at the moment of interruption is only the first few words (and often
            wrong); the command has to be the whole sentence, heard properly."""
            try:
                import shared
                shared.push_state("listening")
            except Exception:
                pass
            # Without echo cancellation the earlier audio is mostly his own voice: keep less of it
            frames = list(heard) if aec_engine.is_cancelling() else list(heard)[-6:]
            quiet, deadline = 0, time.time() + MAX_CAPTURE_SECONDS
            while quiet < END_OF_TURN_FRAMES and time.time() < deadline and my_generation == _generation:
                try:
                    data = stream.read(_FRAME, exception_on_overflow=False)
                except Exception:
                    break
                if not data:
                    continue
                level = _calculate_rms(data)
                gate.feed(level)
                frames.append(data)
                quiet = quiet + 1 if level < max(getattr(gate, "min_rms", 300.0), gate.floor * 2.0) else 0
            text = _transcribe(b"".join(frames)) if len(frames) >= 5 else ""
            return text or heard_so_far

        while not _stop_monitoring_flag.is_set():
            # speak() starts us before TTS has produced audio; wait for playback, stop when it ends.
            if not voice_engine.is_speaking():
                if started:
                    break
                time.sleep(0.05)
                try:  # discard pre-speech audio
                    avail = stream.get_read_available()
                    if avail > 0:
                        stream.read(avail, exception_on_overflow=False)
                except Exception:
                    pass
                continue
            started = True

            try:
                data = stream.read(_FRAME, exception_on_overflow=False)
            except Exception:
                if getattr(stream, "closed", False):
                    break
                time.sleep(0.05)
                continue
            if not data:
                continue

            cancelling = aec_engine.is_cancelling()
            rms = _calculate_rms(data)
            gate.feed(rms)
            heard.append(data)
            if not cancelling:
                recent.append((time.time(), data))
                while len(recent) > _ECHO_WINDOW_S * 10:
                    recent.pop(0)

            # 1. Phonetic / Keyword Interruption via Vosk
            if rec:
                if rec.AcceptWaveform(data):
                    res = json.loads(rec.Result())
                    text = res.get("text", "").lower().strip()
                else:
                    part = json.loads(rec.PartialResult())
                    text = part.get("partial", "").lower().strip()

                if text:
                    intent = pause_resume_intent(text, voice_engine.is_paused())
                    if intent and _is_users_interrupt(text, gate, cancelling, voice_engine.is_self_echo, is_own_echo):
                        set_paused(intent == "pause")
                        consecutive_voice_frames = 0
                        continue
                    matched = [w for w in INTERRUPT_KEYWORDS if w in text]
                    if matched and _is_users_interrupt(text, gate, cancelling, voice_engine.is_self_echo, is_own_echo):
                        vosk_text = text
                        interrupt(text, f"User interrupted with '{matched[0]}': '{text}'")
                        break
                    if matched:
                        rec.Reset()  # drop Alfred's own keyword so it can't linger in later partials
                    # Plain speech: you started talking to him, so he stops and listens. Not when the
                    # words are clearly for someone else in the room ("bro, pass me that").
                    elif (SPEECH_BARGE_IN and len(text.split()) >= SPEECH_MIN_WORDS and not _for_someone_else(text)
                          and _is_users_interrupt(text, gate, cancelling, voice_engine.is_self_echo, is_own_echo)):
                        vosk_text = text
                        interrupt(text, f"User started speaking: '{text}'")
                        break

            # While paused the user is allowed to talk (to say "resume"): no energy cutoff
            if voice_engine.is_paused():
                consecutive_voice_frames = 0
                continue

            # 2. RMS Energy Fallback: sustained loud voice clearly above the residual echo
            if rms > max(2500.0, gate.floor * gate.margin):
                consecutive_voice_frames += 1
                if consecutive_voice_frames >= 4 and (cancelling or not is_own_echo()):  # ~400 ms
                    vosk_text = "[voice energy cutoff]"
                    interrupt("[voice energy cutoff]", f"Loud voice cutoff detected (RMS: {int(rms)})")
                    break
            else:
                consecutive_voice_frames = max(0, consecutive_voice_frames - 1)

        if _interrupted_event.is_set() and not _capture_done.is_set() and my_generation == _generation:
            global _last_interruption_phrase
            phrase = finish_utterance(vosk_text)
            if my_generation == _generation:
                _last_interruption_phrase = phrase
                print(f"[Barge-In] You said: '{phrase}'")

    except Exception:
        # Silently fail if microphone device is locked or unavailable
        pass
    finally:
        _capture_done.set()   # never leave a reader waiting
        if stream:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        if pa:
            try:
                pa.terminate()
            except Exception:
                pass


def _is_users_interrupt(text, gate, cancelling, is_self_echo, is_own_echo) -> bool:
    """
    An interrupt keyword was recognised while Alfred talks. Is it the user, not Alfred?

    - Acoustic: the mic must have been clearly louder than the echo/noise floor
      (InterruptGate). With Windows AEC on, Alfred's residual sits near the floor.
    - Text (second layer): voice_engine.is_self_echo. Under AEC a short keyword
      ("stop", "alfred") with real voice energy is trusted even if Alfred's
      sentence contains that word; longer phrases still go through the text check.
    - Plain mic (no AEC): reject if the recent mic audio correlates with playback.
    """
    if not gate.voice_present():
        return False
    if is_self_echo(text) and not (cancelling and len(text.split()) <= 2):
        return False
    if not cancelling and is_own_echo():
        return False
    return True


def start_monitoring():
    """Starts the concurrent microphone monitor while speech is active."""
    global _monitor_thread, _last_interruption_phrase
    global _generation
    with _lock:
        stop_monitoring()  # Stop any prior monitor
        _generation += 1   # a capture still running for the previous sentence gives way
        _stop_monitoring_flag.clear()
        _interrupted_event.clear()
        _capture_done.set()
        _last_interruption_phrase = ""
        _monitor_thread = threading.Thread(target=_barge_in_worker, daemon=True, name="BargeInMonitor")
        _monitor_thread.start()


def stop_monitoring():
    """Stops the mic monitor thread."""
    global _monitor_thread
    _stop_monitoring_flag.set()
    if _monitor_thread and _monitor_thread.is_alive():
        if threading.current_thread() != _monitor_thread:
            _monitor_thread.join(timeout=0.3)
    _monitor_thread = None


def was_interrupted() -> bool:
    """Returns True if the last speech session was interrupted by the user."""
    return _interrupted_event.is_set()


def get_last_interruption_phrase(wait: float = MAX_CAPTURE_SECONDS + 3.0) -> str:
    """What you said when you interrupted. If you are still mid-sentence this waits for you to
    finish (and for the transcript), so the caller gets the whole command, not its first words."""
    if _interrupted_event.is_set():
        _capture_done.wait(wait)
    return _last_interruption_phrase


_RE_LEAD_IN = re.compile(
    r"^(?:(?:stop|wait|hold on|hang on|one (?:second|sec|minute)|ruko|chup|bas|enough|quiet|okay|ok|no|hey|actually|"
    r"alfred|jarvis|friday|sir)\b[\s,.!]*)+", re.IGNORECASE)


def command_from_interruption(phrase: str) -> str:
    """The request inside an interruption, or "" if it was only "stop".
    'wait, Jarvis, what about tomorrow?' -> 'what about tomorrow?'"""
    text = (phrase or "").strip()
    if not text or text.startswith("["):
        return ""
    rest = _RE_LEAD_IN.sub("", text).strip()
    return rest if len(rest.split()) >= 2 else ""


def _for_someone_else(text: str) -> bool:
    try:
        import directed_speech_engine
        return directed_speech_engine.sounds_like_side_talk(text)
    except Exception:
        return False


def _transcribe(pcm: bytes) -> str:
    """Whisper on the captured interruption (16 kHz mono int16). "" on silence or failure."""
    try:
        import speech_recognition as sr
        import stt_engine
        return stt_engine._transcribe_with_groq(sr.AudioData(pcm, 16000, 2)) or ""
    except Exception as e:
        print(f"[Barge-In] Could not transcribe the interruption: {e}")
        return ""
