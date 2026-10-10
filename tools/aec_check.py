"""
Manual acoustic echo cancellation check.

Plays a spoken phrase through the default speakers while recording the mic, once
with plain capture (AEC off) and once through the Windows Voice Capture DSP (AEC
on), and prints how loud Alfred's own voice is in each recording.

    venv\\Scripts\\python tools\\aec_check.py [--phrase "..."]

Keep the room quiet while it runs (~15 s). Lower "echo dB over room" with AEC
on means less of Alfred reaches the recogniser.
"""
import argparse
import os
import sys
import tempfile
import threading
import time
import wave

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import numpy as np  # noqa: E402

import aec_engine  # noqa: E402

DEFAULT_PHRASE = ("Good evening sir. I have checked your calendar, and you have a meeting at four. "
                  "Shall I stop the music and read your messages?")


def synth_phrase(text: str) -> str:
    """Renders text to a WAV with Windows SAPI (offline, always present)."""
    import comtypes.client
    path = os.path.join(tempfile.gettempdir(), "alfred_aec_check.wav")
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    fmt = comtypes.client.CreateObject("SAPI.SpAudioFormat")
    fmt.Type = 22  # SAFT22kHz16BitMono
    stream.Format = fmt
    stream.Open(path, 3)  # SSFMCreateForWrite
    voice = comtypes.client.CreateObject("SAPI.SpVoice")
    voice.AudioOutputStream = stream
    voice.Speak(text)
    stream.Close()
    return path


def wav_seconds(path: str) -> float:
    with wave.open(path) as w:
        return w.getnframes() / w.getframerate()


def record_while_playing(source_cls, wav_path: str, lead_s: float = 1.0, tail_s: float = 0.8):
    import winsound
    chunks, stop, ready = [], threading.Event(), threading.Event()
    errors = []

    def pump():
        # The DSP must be pulled from the thread that created it, so build it here.
        try:
            src = source_cls()
        except Exception as e:
            errors.append(e)
            ready.set()
            return
        ready.set()
        try:
            while not stop.is_set():
                data = src.pull()
                if data:
                    chunks.append((time.time(), data))
                time.sleep(0.01)
        finally:
            src.close()

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    ready.wait(5)
    if errors:
        raise errors[0]
    time.sleep(lead_s)
    play_start = time.time()
    winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
    dur = wav_seconds(wav_path)
    time.sleep(dur + tail_s)
    play_end = play_start + dur
    stop.set()
    t.join(2)

    # Rebuild a timeline from chunk arrival times (each chunk ends at its timestamp).
    room, echo = [], []
    for ts, data in chunks:
        pcm = np.frombuffer(data, dtype=np.int16).astype(np.float64)
        start = ts - len(pcm) / aec_engine.RATE
        if ts < play_start - 0.1 and start > 0.3 + (play_start - lead_s):
            room.append(pcm)
        elif start > play_start + 0.3 and ts < play_end + 0.3:
            echo.append(pcm)
    rms = lambda parts: float(np.sqrt(np.mean(np.concatenate(parts) ** 2))) if parts else 0.0
    return rms(room), rms(echo)


def describe_output_device():
    """Name of the default speakers; warns when it's headphones (no acoustic echo to cancel)."""
    try:
        from pycaw.pycaw import AudioUtilities
        name = AudioUtilities.GetSpeakers().FriendlyName
    except Exception:
        return
    print(f"Output device: {name}")
    if any(k in name.lower() for k in ("headphone", "headset", "buds", "airpods", "airdopes", "earphone")):
        print("  Note: that looks like headphones; unless they are loud or off your ears, the mic hears "
              "little of them. Use the speakers for a meaningful AEC off/on comparison.")


def db(a, b):
    return 20 * np.log10(max(a, 1e-3) / max(b, 1e-3))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phrase", default=DEFAULT_PHRASE)
    args = ap.parse_args()

    describe_output_device()
    wav_path = synth_phrase(args.phrase)
    print(f"Phrase: {wav_seconds(wav_path):.1f} s through the default speakers.\n")

    results = {}
    for label, cls in (("AEC off (plain mic)", aec_engine._PyAudioSource),
                       ("AEC on  (Voice Capture DSP)", aec_engine._DspSource)):
        try:
            room, echo = record_while_playing(cls, wav_path)
        except Exception as e:
            print(f"{label}: failed: {e}")
            continue
        results[label] = (room, echo)
        print(f"{label}: room rms {room:7.1f} | echo rms while playing {echo:7.1f} | "
              f"echo {db(echo, room):+5.1f} dB over room")
        time.sleep(0.5)

    if len(results) == 2:
        (_, off), (_, on) = results.values()
        print(f"\nEcho reduction with AEC: {db(off, on):.1f} dB "
              f"({'good' if db(off, on) >= 15 else 'weak' if db(off, on) >= 6 else 'not effective'})")


if __name__ == "__main__":
    main()
