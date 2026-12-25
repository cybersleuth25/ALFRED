"""
Stand-in brains for when the main one is out of allowance.

Groq's free plan allows each model 10 requests a minute, 8,000 tokens a minute and 100 requests a
day. The allowances are separate, and so is Gemini's, so a job that would have died with "I couldn't
finish that" carries on with the next model instead. A model that says it is out for hours is left
alone until then, so nobody waits for a refusal that is already known.

Order (after LLM_MODEL): ALFRED_BACKUP_MODELS, comma separated. A name starting with "gemini" goes
to Google with GEMINI_API_KEY; anything else goes to Groq.
"""

import json
import os
import re
import threading
import time
from types import SimpleNamespace as NS

import shared

BACKUPS = os.getenv("ALFRED_BACKUP_MODELS", "qwen/qwen3.8-27b,gemini-flash-lite-latest")
_GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
# Gemini signs its tool calls and wants the signature back; this value is its documented way to say
# "this call was made by another model"
_NO_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}

_RE_SECOND_ANSWER = re.compile(r"(?<=[a-z]{2}[.!?])(?=(?:[A-Z][a-z]+|I)(?:\s|[\u2019'][a-z]))")


def second_answer_at(text: str) -> int:
    """The model sometimes gives its answer twice in one breath, with nothing between: "...a very niche reference.I'm
    not finding any...". Where the second one starts, or 0."""
    m = _RE_SECOND_ANSWER.search(text)
    return m.start() if m else 0


_resting = {}                     # model -> when it may be asked again
_lock = threading.Lock()


class ProviderError(Exception):
    def __init__(self, status_code: int, text: str):
        super().__init__(f"{status_code}: {text}")
        self.status_code = status_code


class GeminiClient:
    """Gemini behind the same chat.completions.create(stream=True) the Groq client offers."""

    def __init__(self, api_key: str):
        self._key = api_key
        self._http = None
        self.chat = NS(completions=self)

    def create(self, **kw):
        if kw.get("stream"):
            return self._stream(**kw)
        said = "".join(c.choices[0].delta.content or "" for c in self._stream(**kw))
        return NS(choices=[NS(message=NS(content=said, tool_calls=None))])

    def _stream(self, **kw):
        import httpx
        if self._http is None:
            self._http = httpx.Client(timeout=httpx.Timeout(30, connect=5), limits=httpx.Limits(keepalive_expiry=90))
        body = {k: v for k, v in kw.items() if k in ("model", "tools", "tool_choice", "temperature", "max_tokens", "reasoning_effort", "response_format")}
        body.update(stream=True, messages=[self._message(m) for m in kw["messages"]])
        with self._http.stream("POST", _GEMINI_URL, headers={"Authorization": f"Bearer {self._key}"}, json=body,
                               **({"timeout": httpx.Timeout(kw["timeout"], connect=3)} if kw.get("timeout") else {})) as r:
            if r.status_code != 200:
                raise ProviderError(r.status_code, r.read().decode("utf-8", "replace")[:600])
            seen = 0
            for line in r.iter_lines():
                if not line.startswith("data:") or line.strip() == "data: [DONE]":
                    continue
                for choice in json.loads(line[5:]).get("choices", [])[:1]:
                    delta = choice.get("delta") or {}
                    calls = []
                    for tc in delta.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        calls.append(NS(index=seen, id=tc.get("id"), extra_content=tc.get("extra_content"),
                                        function=NS(name=fn.get("name"), arguments=fn.get("arguments"))))
                        seen += 1        # Gemini sends each call whole, sometimes all numbered 0
                    yield NS(choices=[NS(delta=NS(content=delta.get("content"), tool_calls=calls or None))])

    @staticmethod
    def _message(m: dict) -> dict:
        if not m.get("tool_calls"):
            return m
        return {**m, "tool_calls": [{**c, "extra_content": c.get("extra_content") or _NO_SIGNATURE} for c in m["tool_calls"]]}


_gemini = None


def _client_for(model: str, groq_client):
    global _gemini
    if not model.startswith("gemini"):
        return groq_client
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return None
    if _gemini is None:
        _gemini = GeminiClient(key)
    return _gemini


def candidates(client, model: str) -> list:
    """[(client, model)] to try in order. Only for the real Groq client: tests and other backends keep
    the plain pair of smart model and fast model."""
    pairs = [(client, model)]
    if isinstance(client, shared._BrainClient):
        for name in (n.strip() for n in BACKUPS.split(",")):
            other = _client_for(name, client) if name else None
            if other is not None:
                pairs.append((other, name))
    if shared.LOCAL_MODEL:
        pairs.append((client, shared.LOCAL_MODEL))
    unique = list({m: (c, m) for c, m in reversed(pairs)}.values())[::-1]
    with _lock:
        ready = [p for p in unique if _resting.get(p[1], 0) <= time.time()]
    return ready or unique


def quietly(**kw):
    """A completion for work behind the scenes (facts, notes, the knowledge graph). Every model has a hundred requests a day or so; these
    used up the ones he answers with, one for each thing said, and by evening he couldn't reply. So: the backups first, his own last."""
    client, model = shared.get_brain()
    pairs = candidates(client, model)
    if isinstance(client, shared._BrainClient):
        pairs = sorted(pairs, key=lambda p: (p[1] == model, "lite" not in p[1]))
    for i, (c, name) in enumerate(pairs):
        try:
            return shared.without_retries(c).chat.completions.create(model=name, **kw)
        except Exception as e:
            rest(name, e)
            if i == len(pairs) - 1:
                raise


def rest(model: str, error: Exception):
    """Note how long this model asked to be left alone."""
    m = re.search(r"try again in\s+(?:(\d+)h)?\s*(?:(\d+)m(?!s))?\s*(?:([\d.]+)\s*(ms|s))?", str(error))
    seconds = 0.0
    if m:
        seconds = 3600 * int(m.group(1) or 0) + 60 * int(m.group(2) or 0)
        seconds += float(m.group(3) or 0) / (1000 if m.group(4) == "ms" else 1)
    status = getattr(error, "status_code", None)
    if not seconds:
        seconds = 60 if status == 429 else 20 if status in (500, 502, 503, 504) else 0
    if seconds:
        with _lock:
            _resting[model] = time.time() + min(seconds, 6 * 3600)
        if seconds > 120:
            print(f"[Brain] {model} is out of allowance for {seconds / 60:.0f} minutes")


def is_unavailable(error: Exception) -> bool:
    """Worth trying another model: over its allowance, overloaded, or unknown to this account."""
    status = getattr(error, "status_code", None)
    return status in (404, 408, 413, 429, 500, 502, 503, 504) or "rate limit" in str(error).lower() or "timed out" in str(error).lower()
