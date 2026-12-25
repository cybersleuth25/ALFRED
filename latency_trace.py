"""Per-turn voice latency tracer.

Stamps four moments of one spoken turn and prints a one-line breakdown when the first
audio of the reply starts playing:

    [Latency] 2210ms from end of speech | silence-wait 650 | STT 380 | LLM->1st sentence 720 | TTS->1st audio 460

- silence-wait: the pause the mic waits for before deciding you've finished (config, not measured)
- STT:          mic closed -> transcript back
- LLM:          transcript -> first sentence ready (includes routing/tools for non-chat turns)
- TTS:          first sentence ready -> audio actually starts

Turns answered without the LLM (canned replies, local commands) simply skip the LLM stage.
Set ALFRED_LATENCY_TRACE=false to silence it.
"""
import os
import threading
import time

_lock = threading.Lock()
_marks: dict = {}
_pause_s = 0.0
_ENABLED = os.getenv("ALFRED_LATENCY_TRACE", "true").lower() != "false"


def start_turn(pause_threshold: float = 0.0):
    """Call the moment the mic stops recording (before transcription)."""
    global _pause_s
    if not _ENABLED:
        return
    with _lock:
        _marks.clear()
        _marks["listen_return"] = time.perf_counter()
        _pause_s = pause_threshold


def mark(stage: str):
    """Stamp a stage once per turn. Ignored if no turn is being traced."""
    if not _ENABLED:
        return
    with _lock:
        if "listen_return" in _marks and stage not in _marks:
            _marks[stage] = time.perf_counter()


def on_playback(path, _now=None):
    """voice_engine playback listener: the first clip that starts playing ends the turn."""
    if path is None or not _ENABLED:
        return
    with _lock:
        if "listen_return" not in _marks or "first_audio" in _marks:
            return
        _marks["first_audio"] = time.perf_counter()
        m = dict(_marks)
        pause_ms = _pause_s * 1000
        _marks.clear()
    if m["first_audio"] - m["listen_return"] > 30:
        return  # nothing was said to that turn; this is a reminder, minutes later

    t0 = m["listen_return"]
    ms = lambda a, b: round((m[b] - m[a]) * 1000)  # noqa: E731
    parts = [f"silence-wait {round(pause_ms)}"]
    prev = "listen_return"
    for key, label in (("stt_done", "STT"), ("llm_first", "LLM->1st sentence"), ("first_audio", "TTS->1st audio")):
        if key in m:
            parts.append(f"{label} {ms(prev, key)}")
            prev = key
    total = round((m["first_audio"] - t0) * 1000 + pause_ms)
    print(f"[Latency] {total}ms from end of speech | " + " | ".join(parts))
