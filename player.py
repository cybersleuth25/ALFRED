"""
Plays his voice, starting before all of it is there.
====================================================

A sentence nobody has asked for before takes Edge 0.5 to 3 s to send, and the last third of that is spent on audio
that isn't needed yet. Windows' own file player (MCI) has to have the whole file, gives a wrong position for the
first second and plays the 0.9 s of silence Edge puts at the end, so the sound goes to waveOut here instead.
Like MCI it follows whichever loudspeaker is the default when a sentence starts.
"""
import asyncio
import ctypes
import io

import numpy as np

AUDIBLE = 0.008         # of full scale
AFTER_LAST_SOUND = 0.15     # seconds a clip goes on after its last audible sound
BEFORE_FIRST_SOUND = 0.03
ENOUGH_TO_START = 0.25      # seconds of sound in hand before the first is played
_UNSETTLED = 1152       # samples at the end of an unfinished mp3 that still change when more arrives


class Arriving:
    """A clip that is still being received. `path` is where the finished file will be."""

    def __init__(self, path: str):
        self.path, self.data, self.done = path, bytearray(), False


def _decode(clip):
    """(mono samples, rate) of what there is of it."""
    import soundfile as sf
    try:
        pcm, rate = sf.read(io.BytesIO(bytes(clip.data)) if isinstance(clip, Arriving) else clip, dtype="float32", always_2d=True)
    except Exception:
        if isinstance(clip, Arriving) and not clip.done:
            return np.zeros(0, np.float32), 0
        raise
    return pcm.mean(axis=1), rate


def playable(pcm, rate: int, done: bool) -> tuple:
    """(first, end): the samples that can be played now. Silence at the end is left out until something follows it."""
    settled = pcm if done else pcm[:max(0, len(pcm) - _UNSETTLED)]
    loud = np.nonzero(np.abs(settled) > AUDIBLE)[0]
    if not len(loud):
        return 0, 0
    end = loud[-1] + 1 + (round(AFTER_LAST_SOUND * rate) if done else 0)
    return max(0, int(loud[0]) - round(BEFORE_FIRST_SOUND * rate)), min(len(settled), int(end))


class _Format(ctypes.Structure):
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", ctypes.c_uint), ("bytes_per_second", ctypes.c_uint),
                ("block", ctypes.c_ushort), ("bits", ctypes.c_ushort), ("extra", ctypes.c_ushort)]


class _Header(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_uint), ("recorded", ctypes.c_uint), ("user", ctypes.c_void_p),
                ("flags", ctypes.c_uint), ("loops", ctypes.c_uint), ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


class Loudspeaker:
    """16-bit mono sound to the default output."""

    def __init__(self, rate: int):
        self._mm, self._handle, self._sent = ctypes.WinDLL("winmm"), ctypes.c_void_p(), []
        for name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
            getattr(self._mm, name).argtypes = [ctypes.c_void_p, ctypes.POINTER(_Header), ctypes.c_uint]
        for name in ("waveOutPause", "waveOutRestart", "waveOutReset", "waveOutClose"):
            getattr(self._mm, name).argtypes = [ctypes.c_void_p]
        self._mm.waveOutOpen.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint, ctypes.POINTER(_Format), ctypes.c_size_t, ctypes.c_size_t, ctypes.c_uint]
        wrong = self._mm.waveOutOpen(ctypes.byref(self._handle), 0xFFFFFFFF, ctypes.byref(_Format(1, 1, rate, rate * 2, 2, 16, 0)), 0, 0, 0)
        if wrong:
            raise OSError(f"no loudspeaker (waveOut error {wrong})")

    def write(self, pcm):
        sound = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()
        buffer = ctypes.create_string_buffer(sound, len(sound))
        header = _Header(ctypes.cast(buffer, ctypes.c_void_p).value, len(sound))
        size = ctypes.sizeof(_Header)
        self._mm.waveOutPrepareHeader(self._handle, ctypes.byref(header), size)
        wrong = self._mm.waveOutWrite(self._handle, ctypes.byref(header), size)
        self._sent.append((header, buffer))     # Windows reads from it until it has been played
        if wrong:
            raise OSError(f"the loudspeaker went away (waveOut error {wrong})")

    def pause(self):
        self._mm.waveOutPause(self._handle)

    def resume(self):
        self._mm.waveOutRestart(self._handle)

    def finished(self) -> bool:
        return all(header.flags & 1 for header, _ in self._sent)        # WHDR_DONE

    def close(self):
        """At once, whatever is still waiting to be played."""
        self._mm.waveOutReset(self._handle)
        for header, _ in self._sent:
            self._mm.waveOutUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(_Header))
        self._mm.waveOutClose(self._handle)


async def play(clip, stop, pause, started, straight_away: bool = False, loudspeaker=Loudspeaker):
    """
    Play a file or an Arriving clip to its last sound, or until `stop` is set; `pause` holds it meanwhile.

    started(skipped)    called as the first sound goes out, with the seconds of the clip that were left out before it
    straight_away       leave out the silence at the beginning (between two sentences it belongs there)
    """
    out, sent, seen = None, 0, None
    try:
        while not stop.is_set():
            if pause.is_set():
                if out:
                    out.pause()
                while pause.is_set() and not stop.is_set():
                    await asyncio.sleep(0.05)
                if out and not stop.is_set():
                    out.resume()
                continue
            done = clip.done if isinstance(clip, Arriving) else True        # read before the data: what follows is then complete
            state = (done, len(clip.data) if isinstance(clip, Arriving) else 0)
            if state != seen:
                seen = state
                pcm, rate = _decode(clip)
                first, end = playable(pcm, rate, done)
                if out is None and end and (done or end - first >= ENOUGH_TO_START * rate):
                    sent = first if straight_away else 0
                    out = loudspeaker(rate)
                    started(sent / rate)
                if out and end > sent:
                    out.write(pcm[sent:end])
                    sent = end
            if done and (out is None or out.finished()):
                break
            await asyncio.sleep(0.02)
    finally:
        if out:
            out.close()
