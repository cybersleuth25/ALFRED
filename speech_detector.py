"""
Tells speech from noise, so that he records when someone talks and only then.

The old trigger was loudness. This mic hisses at about the level it was set to, so he "heard" an empty
room, sent it off to be transcribed and was deaf meanwhile, while a soft voice might not set it off.
Silero VAD (MIT, runs here on the CPU, well under a millisecond per 32 ms of sound) knows what a voice is.
"""

import collections
import importlib.util
import os
import threading

RATE = 16000
WINDOW = 512                    # samples per decision (32 ms): what the model was trained on
_CONTEXT = 64
START, KEEP = 0.5, 0.35         # surer to begin than to carry on, so a trailing word isn't cut off
EARLY = 0.3                     # seconds of quiet after which they may well have finished
ALREADY_TALKING = 0.25      # a voice found this soon (seconds) had started before the recording did

_session = None
_session_lock = threading.Lock()


def _model():
    global _session
    with _session_lock:
        if _session is None:
            import onnxruntime
            package = importlib.util.find_spec("silero_vad")        # located, not imported: that would load torch
            path = os.path.join(os.path.dirname(package.origin), "data", "silero_vad.onnx")
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
            _session = onnxruntime.InferenceSession(path, options, providers=["CPUExecutionProvider"])
        return _session


class SpeechDetector:
    """How likely each 32 ms of a stream is to be speech. Keeps state: one per stream, one thread."""

    def __init__(self):
        self._net = _model()
        self.reset()

    def reset(self):
        import numpy as np
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(_CONTEXT, dtype=np.float32)
        self._carry = b""

    def feed(self, data: bytes) -> float:
        """Any amount of sound: the highest probability among the windows it completes (0 if none)."""
        data = self._carry + data
        size = WINDOW * 2
        whole = len(data) // size * size
        self._carry = data[whole:]
        return max((self(data[i:i + size]) for i in range(0, whole, size)), default=0.0)

    def __call__(self, window: bytes) -> float:
        import numpy as np
        pcm = np.frombuffer(window, dtype=np.int16).astype(np.float32) / 32768.0
        joined = np.concatenate([self._context, pcm])
        probability, self._state = self._net.run(None, {"input": joined[None, :], "state": self._state, "sr": np.array(RATE, dtype=np.int64)})
        self._context = pcm[-_CONTEXT:]
        return float(probability[0][0])


def record_utterance(read, speech, *, start_timeout: float, pause: float, max_seconds: float = 25.0,
                     before: bytes = b"", lead_in: bytes = b"", preroll: float = 0.6, min_speech: float = 0.16, give_up=None,
                     on_pause=None):
    """
    Wait for someone to speak and return everything they said (16-bit mono), or None if nobody did.

    read(n)   the next n samples as bytes;  speech(window) -> probability of speech
    pause     how long they must be quiet before they are done
    before    sound already heard that belongs to it (the name that woke him); recording starts at once
    lead_in   sound from just before; only kept if someone is already talking when the recording starts
    give_up   called now and then; True ends the wait
    on_pause  called with everything so far as soon as they fall quiet (EARLY), and again if they go on and stop once more:
              when the pause turns out to be the end, the last call had all of it
    A click or a cough is shorter than min_speech and doesn't count as an utterance.
    """
    step = WINDOW / RATE
    lead = collections.deque(maxlen=max(1, round(preroll / step)))
    recent = collections.deque(maxlen=5)
    taken = [before] if before else []
    talking, voiced, quiet, waited, length = bool(before), 0.0, 0.0, 0.0, 0.0
    told = 0.0              # how much speech the last on_pause had in it
    while True:
        window = read(WINDOW)
        probability = speech(window)
        if not talking:
            lead.append(window)
            recent.append(probability >= START)
            waited += step
            if sum(recent) >= 3:
                talking, quiet = True, 0.0
                voiced = sum(recent) * step
                taken = ([lead_in] if lead_in and waited <= ALREADY_TALKING else []) + list(lead)
                length = len(taken) * step
            elif waited >= start_timeout or (give_up and give_up()):
                return None
            continue
        taken.append(window)
        length += step
        if probability >= KEEP:
            voiced += step
            quiet = 0.0
        else:
            quiet += step
        if on_pause and quiet >= EARLY and voiced >= min_speech and voiced - told > 0.1:      # a crackle since then is nothing new
            on_pause(b"".join(taken))
            told = voiced
        if quiet >= pause or length >= max_seconds:
            if voiced >= min_speech or before:
                return b"".join(taken)
            talking = False
            told = 0.0
            lead.clear()
            recent.clear()
