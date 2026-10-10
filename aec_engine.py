"""
Acoustic echo cancellation (AEC) for Alfred's microphone.
=========================================================
Alfred talks through the speakers and listens through the mic, so without AEC
he hears himself. This module gives every capture path (Vosk wake word,
listen_for_command, the barge-in monitor) ONE shared, echo-cancelled 16 kHz
mono int16 mic stream.

Backend: the Windows Voice Capture DSP (CLSID_CWMAudioAEC, mfwmaaec.dll), the
same AEC Windows uses for communications apps. In "source mode" the DSP opens
the default mic AND a loopback of the default speakers itself, so its echo
reference is exactly what the speakers play (Alfred's TTS, whatever player
voice_engine uses), with no need to decode TTS files or line up timestamps.

If the DSP can't be created (STT_AEC=off, non-Windows, COM failure), capture
falls back to a plain PyAudio stream and `echo_gate` (pure logic, in this file)
plus voice_engine's playback hook give a correlation-based second opinion.
The text-level guards (voice_engine.is_self_echo, stt_guard) stay on top.
"""
import os
import sys
import time
import threading
import collections

RATE = 16000
SAMPLE_WIDTH = 2
_FRAME_MS = 10                      # DSP produces audio in 10 ms quanta
_FRAME_BYTES = RATE * SAMPLE_WIDTH * _FRAME_MS // 1000
_MAX_BUFFER_S = 4.0                 # per-reader backlog cap; older audio is dropped


def aec_enabled() -> bool:
    return os.getenv("STT_AEC", "on").strip().lower() not in ("off", "0", "false", "no")


# ─────────────────────────────────────────────────────────────────────────────
# Voice Capture DSP via comtypes
# ─────────────────────────────────────────────────────────────────────────────
def _build_dmo_bindings():
    """Defines the COM interfaces lazily so importing this module never needs comtypes."""
    import ctypes
    from ctypes import POINTER, Structure, c_void_p, c_ulong, c_long, c_longlong, c_ushort, c_ubyte, byref
    import comtypes
    from comtypes import GUID, IUnknown, COMMETHOD, HRESULT

    DWORD = c_ulong

    class DMO_MEDIA_TYPE(Structure):
        _fields_ = [("majortype", GUID), ("subtype", GUID), ("bFixedSizeSamples", c_long),
                    ("bTemporalCompression", c_long), ("lSampleSize", c_ulong), ("formattype", GUID),
                    ("pUnk", c_void_p), ("cbFormat", c_ulong), ("pbFormat", c_void_p)]

    class WAVEFORMATEX(Structure):
        _pack_ = 1
        _fields_ = [("wFormatTag", c_ushort), ("nChannels", c_ushort), ("nSamplesPerSec", c_ulong),
                    ("nAvgBytesPerSec", c_ulong), ("nBlockAlign", c_ushort), ("wBitsPerSample", c_ushort),
                    ("cbSize", c_ushort)]

    class IMediaBuffer(IUnknown):
        _iid_ = GUID("{59eff8b9-938c-4a26-82f2-95cb84cdc837}")
        _methods_ = [
            COMMETHOD([], HRESULT, "SetLength", (["in"], DWORD, "cbLength")),
            COMMETHOD([], HRESULT, "GetMaxLength", (["out"], POINTER(DWORD), "pcbMaxLength")),
            COMMETHOD([], HRESULT, "GetBufferAndLength",
                      (["out"], POINTER(POINTER(c_ubyte)), "ppBuffer"), (["out"], POINTER(DWORD), "pcbLength")),
        ]

    class DMO_OUTPUT_DATA_BUFFER(Structure):
        _fields_ = [("pBuffer", c_void_p), ("dwStatus", DWORD),
                    ("rtTimestamp", c_longlong), ("rtTimelength", c_longlong)]

    class IMediaObject(IUnknown):
        _iid_ = GUID("{d8ad0f58-5494-4102-97c5-ec798e59bcf4}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetStreamCount", (["out"], POINTER(DWORD)), (["out"], POINTER(DWORD))),
            COMMETHOD([], HRESULT, "GetInputStreamInfo", (["in"], DWORD), (["out"], POINTER(DWORD))),
            COMMETHOD([], HRESULT, "GetOutputStreamInfo", (["in"], DWORD), (["out"], POINTER(DWORD))),
            COMMETHOD([], HRESULT, "GetInputType", (["in"], DWORD), (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetOutputType", (["in"], DWORD), (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "SetInputType", (["in"], DWORD), (["in"], c_void_p), (["in"], DWORD)),
            COMMETHOD([], HRESULT, "SetOutputType", (["in"], DWORD), (["in"], POINTER(DMO_MEDIA_TYPE)), (["in"], DWORD)),
            COMMETHOD([], HRESULT, "GetInputCurrentType", (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetOutputCurrentType", (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetInputSizeInfo", (["in"], DWORD), (["in"], c_void_p), (["in"], c_void_p), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetOutputSizeInfo", (["in"], DWORD), (["in"], c_void_p), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetInputMaxLatency", (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "SetInputMaxLatency", (["in"], DWORD), (["in"], c_longlong)),
            COMMETHOD([], HRESULT, "Flush"),
            COMMETHOD([], HRESULT, "Discontinuity", (["in"], DWORD)),
            COMMETHOD([], HRESULT, "AllocateStreamingResources"),
            COMMETHOD([], HRESULT, "FreeStreamingResources"),
            COMMETHOD([], HRESULT, "GetInputStatus", (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "ProcessInput", (["in"], DWORD), (["in"], c_void_p), (["in"], DWORD),
                      (["in"], c_longlong), (["in"], c_longlong)),
            COMMETHOD([], HRESULT, "ProcessOutput", (["in"], DWORD), (["in"], DWORD),
                      (["in"], POINTER(DMO_OUTPUT_DATA_BUFFER)), (["in"], POINTER(DWORD))),
            COMMETHOD([], HRESULT, "Lock", (["in"], c_long)),
        ]

    class PROPERTYKEY(Structure):
        _fields_ = [("fmtid", GUID), ("pid", DWORD)]

    class PROPVARIANT(Structure):
        _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                    ("lVal", c_long), ("pad", c_long), ("pad2", c_longlong)]

    class IPropertyStore(IUnknown):
        _iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(DWORD))),
            COMMETHOD([], HRESULT, "GetAt", (["in"], DWORD), (["in"], c_void_p)),
            COMMETHOD([], HRESULT, "GetValue", (["in"], POINTER(PROPERTYKEY)), (["in"], POINTER(PROPVARIANT))),
            COMMETHOD([], HRESULT, "SetValue", (["in"], POINTER(PROPERTYKEY)), (["in"], POINTER(PROPVARIANT))),
            COMMETHOD([], HRESULT, "Commit"),
        ]

    HRESULT_T = ctypes.c_long
    _QI = ctypes.WINFUNCTYPE(HRESULT_T, c_void_p, POINTER(GUID), POINTER(c_void_p))
    _REF = ctypes.WINFUNCTYPE(c_ulong, c_void_p)
    _SETLEN = ctypes.WINFUNCTYPE(HRESULT_T, c_void_p, DWORD)
    _GETMAX = ctypes.WINFUNCTYPE(HRESULT_T, c_void_p, POINTER(DWORD))
    _GETBUF = ctypes.WINFUNCTYPE(HRESULT_T, c_void_p, POINTER(c_void_p), POINTER(DWORD))

    class _Vtbl(Structure):
        _fields_ = [("QueryInterface", _QI), ("AddRef", _REF), ("Release", _REF),
                    ("SetLength", _SETLEN), ("GetMaxLength", _GETMAX), ("GetBufferAndLength", _GETBUF)]

    class _Obj(Structure):
        _fields_ = [("lpVtbl", POINTER(_Vtbl))]

    _IIDS = {str(GUID("{00000000-0000-0000-C000-000000000046}")), str(IMediaBuffer._iid_)}

    class MediaBuffer:
        """
        Minimal IMediaBuffer the DSP writes its output into, as a hand-built vtable.
        (comtypes.COMObject crashed inside ProcessOutput on this Python.) The DSP
        only borrows it for the duration of ProcessOutput, so ref counting is a no-op;
        the Python object owns the memory and must outlive the DSP's use of it.
        """

        def __init__(self, size):
            self._buf = (c_ubyte * size)()
            self._max = size
            self.length = 0

            def qi(this, riid, ppv):
                if riid and str(riid[0]) in _IIDS:
                    ppv[0] = this
                    return 0
                ppv[0] = None
                return -2147467262  # E_NOINTERFACE

            def setlen(this, n):
                if n > self._max:
                    return -2147024809  # E_INVALIDARG
                self.length = n
                return 0

            def getmax(this, p):
                p[0] = self._max
                return 0

            def getbuf(this, pp, pn):
                if pp:
                    pp[0] = ctypes.addressof(self._buf)
                if pn:
                    pn[0] = self.length
                return 0

            self._vtbl = _Vtbl(_QI(qi), _REF(lambda this: 1), _REF(lambda this: 1),
                               _SETLEN(setlen), _GETMAX(getmax), _GETBUF(getbuf))
            self._obj = _Obj(ctypes.pointer(self._vtbl))

        @property
        def ptr(self) -> int:
            return ctypes.addressof(self._obj)

        def take(self) -> bytes:
            data = bytes(self._buf[: self.length])
            self.length = 0
            return data

    return dict(ctypes=ctypes, comtypes=comtypes, GUID=GUID, byref=byref, DMO_MEDIA_TYPE=DMO_MEDIA_TYPE,
                WAVEFORMATEX=WAVEFORMATEX, IMediaBuffer=IMediaBuffer, IMediaObject=IMediaObject,
                DMO_OUTPUT_DATA_BUFFER=DMO_OUTPUT_DATA_BUFFER, PROPERTYKEY=PROPERTYKEY,
                PROPVARIANT=PROPVARIANT, IPropertyStore=IPropertyStore, MediaBuffer=MediaBuffer)


_CLSID_CWMAudioAEC = "{745057C7-F353-4F2D-A7EE-58434477730E}"
_AEC_FMTID = "{6f52c567-0360-4bd2-9617-ccbf1421c939}"
_PID_SYSTEM_MODE = 2        # VT_I4: SINGLE_CHANNEL_AEC = 0
_PID_DMO_SOURCE_MODE = 3    # VT_BOOL: TRUE = DSP captures mic + speaker loopback itself
_PID_FEATURE_MODE = 5       # VT_BOOL: allow feature overrides below
_PID_FEATR_NS = 8           # VT_I4: noise suppression 0/1
_PID_FEATR_AGC = 9          # VT_BOOL: automatic gain control
_PID_FEATR_CENTER_CLIP = 12 # VT_BOOL: clip residual echo
_DMO_INCOMPLETE = 0x01000000


class _DspSource:
    """Pulls echo-cancelled 10 ms frames from the Voice Capture DSP. Use from one thread."""

    def __init__(self):
        b = _build_dmo_bindings()
        self._b = b
        comtypes, GUID, ctypes = b["comtypes"], b["GUID"], b["ctypes"]
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # thread already initialised (comtypes does it on import); any apartment works
        self._dmo = comtypes.CoCreateInstance(GUID(_CLSID_CWMAudioAEC), interface=b["IMediaObject"],
                                              clsctx=comtypes.CLSCTX_INPROC_SERVER)
        props = self._dmo.QueryInterface(b["IPropertyStore"])

        def setprop(pid, vt, value):
            key = b["PROPERTYKEY"](GUID(_AEC_FMTID), pid)
            pv = b["PROPVARIANT"]()
            pv.vt = vt
            pv.lVal = value
            props.SetValue(ctypes.byref(key), ctypes.byref(pv))

        VT_I4, VT_BOOL, TRUE = 3, 11, -1
        setprop(_PID_SYSTEM_MODE, VT_I4, 0)
        setprop(_PID_DMO_SOURCE_MODE, VT_BOOL, TRUE)
        # Feature tweaks are optional; a DSP build that rejects one still cancels echo.
        for pid, vt, val in ((_PID_FEATURE_MODE, VT_BOOL, TRUE),
                             (_PID_FEATR_NS, VT_I4, 1),
                             # AGC would ride the gain under Vosk/energy thresholds; keep levels honest.
                             (_PID_FEATR_AGC, VT_BOOL, 0),
                             (_PID_FEATR_CENTER_CLIP, VT_BOOL, TRUE)):
            try:
                setprop(pid, vt, val)
            except Exception as e:
                if os.getenv("STT_AEC_DEBUG"):
                    print(f"[AEC] DSP property {pid} not set: {e}")

        wfx = b["WAVEFORMATEX"](1, 1, RATE, RATE * SAMPLE_WIDTH, SAMPLE_WIDTH, 16, 0)
        self._wfx = wfx
        mt = b["DMO_MEDIA_TYPE"]()
        mt.majortype = GUID("{73647561-0000-0010-8000-00AA00389B71}")   # MEDIATYPE_Audio
        mt.subtype = GUID("{00000001-0000-0010-8000-00AA00389B71}")     # MEDIASUBTYPE_PCM
        mt.bFixedSizeSamples = 1
        mt.lSampleSize = SAMPLE_WIDTH
        mt.formattype = GUID("{05589f81-c356-11ce-bf01-00aa0055595a}")  # FORMAT_WaveFormatEx
        mt.cbFormat = ctypes.sizeof(wfx)
        mt.pbFormat = ctypes.cast(ctypes.pointer(wfx), ctypes.c_void_p)
        self._dmo.SetOutputType(0, ctypes.byref(mt), 0)
        self._dmo.AllocateStreamingResources()

        self._mb = b["MediaBuffer"](RATE * SAMPLE_WIDTH)  # 1 s of room per call
        self._odb = b["DMO_OUTPUT_DATA_BUFFER"]()
        self._odb.pBuffer = self._mb.ptr
        self._status = ctypes.c_ulong()

    def pull(self) -> bytes:
        """All audio the DSP has ready right now (possibly b'')."""
        out = []
        while True:
            self._odb.dwStatus = 0
            ctypes = self._b["ctypes"]
            self._dmo.ProcessOutput(0, 1, ctypes.byref(self._odb), ctypes.byref(self._status))
            chunk = self._mb.take()
            if chunk:
                out.append(chunk)
            if not (self._odb.dwStatus & _DMO_INCOMPLETE):
                break
        return b"".join(out)

    def close(self):
        try:
            self._dmo.FreeStreamingResources()
        except Exception:
            pass
        self._odb.pBuffer = None
        self._dmo = None


class _PyAudioSource:
    """Plain mic, no AEC. Same pull() contract as _DspSource."""

    def __init__(self):
        import pyaudio
        self._pa = pyaudio.PyAudio()
        self._stream = self._pa.open(format=pyaudio.paInt16, channels=1, rate=RATE, input=True,
                                     frames_per_buffer=RATE // 100)

    def pull(self) -> bytes:
        n = self._stream.get_read_available()
        if n <= 0:
            return b""
        return self._stream.read(n, exception_on_overflow=False)

    def close(self):
        try:
            self._stream.stop_stream()
            self._stream.close()
        finally:
            self._pa.terminate()


# ─────────────────────────────────────────────────────────────────────────────
# Shared capture hub: one device, many readers
# ─────────────────────────────────────────────────────────────────────────────
class _Reader:
    """A subscriber's view of the shared mic: blocking read(n_frames) like a PyAudio stream."""

    def __init__(self, hub):
        self._hub = hub
        self._buf = bytearray()
        self._cv = threading.Condition()
        self.closed = False

    def _push(self, data: bytes):
        with self._cv:
            self._buf.extend(data)
            cap = int(_MAX_BUFFER_S * RATE * SAMPLE_WIDTH)
            if len(self._buf) > cap:
                del self._buf[: len(self._buf) - cap]
            self._cv.notify_all()

    def read(self, n_frames: int, exception_on_overflow: bool = False, timeout: float = 5.0) -> bytes:
        need = n_frames * SAMPLE_WIDTH
        deadline = time.time() + timeout
        with self._cv:
            while len(self._buf) < need and not self.closed and self._hub.alive:
                left = deadline - time.time()
                if left <= 0:
                    break
                self._cv.wait(left)
            if len(self._buf) < need:
                if self.closed or not self._hub.alive:
                    raise IOError("AEC capture stopped")
                data = bytes(self._buf) + b"\x00" * (need - len(self._buf))  # timed out: pad
                self._buf.clear()
                return data
            data = bytes(self._buf[:need])
            del self._buf[:need]
            return data

    def get_read_available(self) -> int:
        with self._cv:
            return len(self._buf) // SAMPLE_WIDTH

    def flush(self):
        with self._cv:
            self._buf.clear()

    def close(self):
        self.closed = True
        with self._cv:
            self._cv.notify_all()
        self._hub._unsubscribe(self)

    # PyAudio-stream compatibility for callers that tidy up generically
    def stop_stream(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _CaptureHub:
    def __init__(self):
        self._readers = []
        self._lock = threading.Lock()
        self._thread = None
        self.alive = False
        self.backend = None          # "dsp" | "pyaudio"
        self._ready = threading.Event()
        self._error = None

    def subscribe(self) -> _Reader:
        with self._lock:
            if not self.alive:
                self._start()
            r = _Reader(self)
            self._readers.append(r)
            return r

    def _unsubscribe(self, reader):
        with self._lock:
            if reader in self._readers:
                self._readers.remove(reader)

    def _start(self):
        self._ready.clear()
        self._error = None
        self.alive = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="AecCapture")
        self._thread.start()
        self._ready.wait(5.0)
        if not self.alive:
            raise IOError(f"mic capture failed: {self._error}")

    def _open_source(self):
        if aec_enabled() and sys.platform == "win32":
            try:
                src = _DspSource()
                self.backend = "dsp"
                return src
            except Exception as e:
                print(f"[AEC] Voice Capture DSP unavailable ({e}); using plain mic.")
        src = _PyAudioSource()
        self.backend = "pyaudio"
        return src

    def _run(self):
        try:
            src = self._open_source()
        except Exception as e:
            self._error = e
            self.alive = False
            self._ready.set()
            return
        print(f"[AEC] Mic capture started ({'Windows Voice Capture DSP echo cancellation' if self.backend == 'dsp' else 'no echo cancellation'}).")
        self._ready.set()
        idle_since = None
        try:
            while self.alive:
                data = src.pull()
                if data:
                    with self._lock:
                        readers = list(self._readers)
                    for r in readers:
                        r._push(data)
                # Release the mic after a few idle seconds so other apps (and a restarted Alfred) can use it.
                with self._lock:
                    if self._readers:
                        idle_since = None
                    elif idle_since is None:
                        idle_since = time.time()
                    elif time.time() - idle_since > 10.0:
                        self.alive = False
                        break
                time.sleep(_FRAME_MS / 1000)
        except Exception as e:
            print(f"[AEC] Capture error: {e}")
        finally:
            self.alive = False
            try:
                src.close()
            except Exception:
                pass
            with self._lock:
                readers = list(self._readers)
            for r in readers:
                with r._cv:
                    r._cv.notify_all()


_hub = _CaptureHub()
_hub_lock = threading.Lock()


def open_stream() -> _Reader:
    """Subscribe to the shared (echo-cancelled when available) 16 kHz mono int16 mic."""
    with _hub_lock:
        return _hub.subscribe()


def active_backend() -> str:
    """"dsp" when Windows AEC is running, "pyaudio" for a plain mic, None before first use."""
    return _hub.backend if _hub.alive else None


def is_cancelling() -> bool:
    return active_backend() == "dsp"


# ─────────────────────────────────────────────────────────────────────────────
# speech_recognition adapter
# ─────────────────────────────────────────────────────────────────────────────
def make_sr_source():
    """A speech_recognition AudioSource reading the shared AEC stream, usable as `with src as s:`."""
    import speech_recognition as sr

    class AecMicrophone(sr.AudioSource):
        def __init__(self):
            self.SAMPLE_RATE = RATE
            self.SAMPLE_WIDTH = SAMPLE_WIDTH
            self.CHUNK = 1024
            self.format = None
            self.stream = None

        def __enter__(self):
            self.stream = open_stream()
            return self

        def __exit__(self, *exc):
            if self.stream:
                self.stream.close()
            self.stream = None

    return AecMicrophone()


# ─────────────────────────────────────────────────────────────────────────────
# Reference-correlation echo gate (fallback + barge-in second opinion). Pure numpy.
# ─────────────────────────────────────────────────────────────────────────────
def _envelope(x, hop):
    import numpy as np
    x = np.asarray(x, dtype=np.float64)
    n = len(x) // hop
    if n == 0:
        return np.zeros(0)
    return np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))


def echo_score(mic, ref, max_lag: int, hop: int = 160) -> float:
    """
    How much of `mic` is explained by `ref` (Alfred's playback), 0..1.

    Rooms smear the waveform (reverb, speaker EQ), so raw sample correlation is
    weak; the 10 ms energy *envelope* survives. We take the best normalized
    correlation of the mic envelope against the reference envelope over all
    delays 0..max_lag samples (speaker→mic latency). `ref` must start at the
    earliest plausible playback time for the first mic sample and be at least
    len(mic) + max_lag long.
    """
    import numpy as np
    me = _envelope(mic, hop)
    re_ = _envelope(ref, hop)
    if len(me) < 4 or len(re_) < len(me):
        return 0.0
    me = me - me.mean()
    mn = np.linalg.norm(me)
    if mn < 1e-9:
        return 0.0
    best = 0.0
    for lag in range(0, min(max_lag // hop, len(re_) - len(me)) + 1):
        seg = re_[lag: lag + len(me)]
        seg = seg - seg.mean()
        sn = np.linalg.norm(seg)
        if sn < 1e-9:
            continue
        best = max(best, float(np.dot(me, seg) / (mn * sn)))
    return max(0.0, best)


def is_echo(mic, ref, max_lag: int = 4800, threshold: float = 0.8) -> bool:
    """True when the mic segment looks like Alfred's own playback (see echo_score)."""
    return echo_score(mic, ref, max_lag) >= threshold


class InterruptGate:
    """
    Decides whether audio heard while Alfred speaks is the user barging in.

    A keyword match alone is not enough (his own speech contains "stop", "hey",
    his name...). We also require that the mic was *loud above the residual
    echo floor* recently: with AEC the leftover speaker echo is quiet, while a
    person speaking at the mic is not. The floor tracks the AEC output level
    while Alfred talks, so a loud room or weak AEC raises the bar automatically.
    """

    def __init__(self, rate: int = RATE, window_s: float = 1.2, margin: float = 3.0, min_rms: float = 300.0):
        self.rate = rate
        self.margin = margin
        self.min_rms = min_rms
        self._levels = collections.deque(maxlen=max(1, int(window_s * 10)))  # 100 ms frames
        self._floor = None

    def feed(self, frame_rms: float):
        """Call once per ~100 ms frame with the frame's RMS."""
        self._levels.append(frame_rms)
        # Slow-rising, fast-falling floor estimate (minimum-statistics style).
        if self._floor is None:
            self._floor = frame_rms
        elif frame_rms < self._floor:
            self._floor = 0.7 * self._floor + 0.3 * frame_rms
        else:
            self._floor = 0.98 * self._floor + 0.02 * frame_rms

    @property
    def floor(self) -> float:
        return self._floor or 0.0

    def voice_present(self) -> bool:
        """Some recent frame stood clearly above the echo/noise floor."""
        if not self._levels:
            return False
        need = max(self.min_rms, self.floor * self.margin)
        return max(self._levels) >= need

    def should_interrupt(self, keyword_hit: bool) -> bool:
        return keyword_hit and self.voice_present()


class PlaybackReference:
    """
    Timeline of what Alfred has played, resampled to 16 kHz, fed by
    voice_engine's playback hook. Lets the plain-mic fallback ask "is this mic
    audio just our own voice?" via echo_score.
    """

    def __init__(self, keep_s: float = 20.0, rate: int = RATE):
        self.rate = rate
        self.keep_s = keep_s
        self._clips = []           # [start_time, end_time, float64 pcm]
        self._lock = threading.Lock()
        self._loader = None        # path -> (pcm, rate); injectable for tests

    def _load(self, path):
        if self._loader:
            return self._loader(path)
        import soundfile as sf
        data, sr = sf.read(path, dtype="float64", always_2d=True)
        return data.mean(axis=1) * 32767.0, sr

    def on_playback(self, path, t):
        with self._lock:
            if self._clips and self._clips[-1][1] is None:
                self._clips[-1][1] = t           # previous clip stopped (or was cut off)
            self._clips = [c for c in self._clips if c[1] is None or t - c[1] < self.keep_s]
        if path is None:
            return
        try:
            pcm, sr = self._load(path)
        except Exception:
            return
        pcm = resample(pcm, sr, self.rate)
        with self._lock:
            self._clips.append([t, None, pcm])

    def segment(self, t0: float, seconds: float):
        """Reference audio from wall-clock t0 for `seconds` (zeros where nothing played)."""
        import numpy as np
        n = int(round(seconds * self.rate))
        out = np.zeros(n)
        with self._lock:
            clips = list(self._clips)
        for start, end, pcm in clips:
            played = pcm if end is None else pcm[: max(0, int((end - start) * self.rate))]
            off = int(round((start - t0) * self.rate))  # where the clip starts inside out
            a, b = max(0, off), min(n, off + len(played))
            if a < b:
                out[a:b] += played[a - off: b - off]
        return out

    def recently_playing(self, t: float, within_s: float = 1.0) -> bool:
        with self._lock:
            return any(end is None or t - end < within_s for _, end, _ in self._clips)


def resample(pcm, src_rate: int, dst_rate: int):
    import numpy as np
    pcm = np.asarray(pcm, dtype=np.float64)
    if src_rate == dst_rate or len(pcm) == 0:
        return pcm
    n = int(round(len(pcm) * dst_rate / src_rate))
    return np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm)


playback_reference = PlaybackReference()


def install_playback_hook():
    """Subscribe the shared PlaybackReference to voice_engine's playback events (idempotent)."""
    try:
        import voice_engine
        voice_engine.add_playback_listener(playback_reference.on_playback)
    except Exception:
        pass
