"""
Edge TTS on a line that is already open.
========================================

edge_tts opens a new connection for every sentence, and half a second to a second of each reply went on that:
measured here, 0.9-1.3 s for a short sentence with it, 0.3 s on a connection that was waiting. So when you stop
speaking, get_ready() dials, and by the time there is something to say the line is open.

The service hangs up on an idle connection after about fifteen seconds, so none is kept longer than MAX_IDLE.
Anything unexpected raises, and voice_engine then uses edge_tts the ordinary way.
"""
import asyncio
import json
import threading
import time

import aiohttp
from edge_tts import Communicate
from edge_tts import communicate as _edge

MAX_IDLE = 11.0
KEEP_READY = 25.0       # how long after you stop speaking a line is kept open
LINES = 2
_CONFIG = {"context": {"synthesis": {"audio": {
    "metadataoptions": {"sentenceBoundaryEnabled": "false", "wordBoundaryEnabled": "false"},
    "outputFormat": "audio-24khz-48kbitrate-mono-mp3"}}}}

_lock = threading.Lock()
_loop = None
_session = None
_open = []              # [(websocket, when it was last used)]
_ready_until = 0.0
_keeper = None


def _get_loop():
    global _loop
    with _lock:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="EdgeVoice").start()
        return _loop


async def _dial():
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(trust_env=True)
    ws = await asyncio.wait_for(_session.ws_connect(
        f"{_edge.WSS_URL}&ConnectionId={_edge.connect_id()}&Sec-MS-GEC={_edge.DRM.generate_sec_ms_gec()}"
        f"&Sec-MS-GEC-Version={_edge.SEC_MS_GEC_VERSION}",
        compress=15, headers=_edge.DRM.headers_with_muid(_edge.WSS_HEADERS), ssl=_edge._SSL_CTX), 5)
    await ws.send_str(f"X-Timestamp:{_edge.date_to_string()}\r\nContent-Type:application/json; charset=utf-8\r\n"
                      f"Path:speech.config\r\n\r\n{json.dumps(_CONFIG)}\r\n")
    return ws


def _usable(ws, used_at) -> bool:
    return not ws.closed and time.monotonic() - used_at < MAX_IDLE


async def _hang_up_stale():
    for line in [x for x in _open if not _usable(*x)]:
        _open.remove(line)
        await line[0].close()


async def _keep_ready():
    global _keeper
    try:
        while time.monotonic() < _ready_until:
            await _hang_up_stale()
            missing = LINES - len(_open)
            if missing > 0:
                for ws in await asyncio.gather(*(_dial() for _ in range(missing)), return_exceptions=True):
                    if isinstance(ws, BaseException):
                        await asyncio.sleep(1)      # no network; no hurry either
                    else:
                        _open.append((ws, time.monotonic()))
            await asyncio.sleep(0.5)
        while _open:
            await _open.pop()[0].close()
    finally:
        _keeper = None


def get_ready():
    """Something will probably be said in a moment. Returns at once."""
    global _ready_until
    _ready_until = time.monotonic() + KEEP_READY

    def start():
        global _keeper
        if _keeper is None:
            _keeper = asyncio.ensure_future(_keep_ready())
    _get_loop().call_soon_threadsafe(start)


async def _speak(text: str, voice: str, rate: str, pitch: str, on_audio=None) -> bytes:
    request = Communicate(text, voice, rate=rate, pitch=pitch)      # checks the settings and escapes the text
    parts = list(request.texts)
    await _hang_up_stale()
    ws = _open.pop(0)[0] if _open else await _dial()
    audio, finished = bytearray(), False
    try:
        for part in parts:
            await ws.send_str(_edge.ssml_headers_plus_data(
                _edge.connect_id(), _edge.date_to_string(), _edge.mkssml(request.tts_config, part)))
            async for message in ws:
                if message.type == aiohttp.WSMsgType.BINARY:
                    header = int.from_bytes(message.data[:2], "big")
                    audio += message.data[2 + header:]
                    if on_audio and len(message.data) > 2 + header:
                        on_audio(message.data[2 + header:])
                elif message.type == aiohttp.WSMsgType.TEXT and "Path:turn.end" in message.data:
                    break
            else:
                raise ConnectionError(f"hung up on ({ws.close_code})")
        finished = True
    finally:
        if finished:
            _open.append((ws, time.monotonic()))        # good for the next sentence
        else:
            await ws.close()
    if not audio:
        raise ValueError("no audio")
    return bytes(audio)


async def clip(text: str, voice: str, rate: str, pitch: str, timeout: float = 6.0, on_audio=None) -> bytes:
    """The spoken text as mp3. Call it from any event loop. on_audio gets each piece as it comes, on this module's thread."""
    job = asyncio.run_coroutine_threadsafe(asyncio.wait_for(_speak(text, voice, rate, pitch, on_audio), timeout), _get_loop())
    return await asyncio.wrap_future(job)
