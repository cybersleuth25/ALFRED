"""
Digest store + quality scoring for Alfred's morning briefing and evening debrief.
================================================================================
Modelled on OpenJarvis' DigestStore / DigestEvaluator:

  * Every delivered digest is saved as a DigestArtifact (text, sources used, model, score,
    judge feedback, whether it was regenerated, where it was delivered).
  * `evaluate()` asks a model to grade a draft against the data it was built from. Callers
    regenerate once, with the feedback, when the score is below SCORE_THRESHOLD.
    Evaluator failures are ignored (returns None) so a digest is never blocked by the judge.
"""

import os
import json
import re
import sqlite3
import threading
import datetime
from dataclasses import dataclass, field, asdict
from typing import Callable, List, Optional, Tuple

SCORE_THRESHOLD = 7.0
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Alfred_Workspace", "digests.sqlite")

_lock = threading.Lock()


@dataclass
class DigestArtifact:
    kind: str                                   # "morning" | "evening"
    text: str
    sources: List[str] = field(default_factory=list)
    model: str = ""
    score: Optional[float] = None
    feedback: str = ""
    regenerated: bool = False
    channels: List[str] = field(default_factory=list)
    created_at: str = ""
    id: Optional[int] = None


def _connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS digests (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               kind TEXT NOT NULL,
               created_at TEXT NOT NULL,
               text TEXT NOT NULL,
               sources TEXT NOT NULL DEFAULT '[]',
               model TEXT NOT NULL DEFAULT '',
               score REAL,
               feedback TEXT NOT NULL DEFAULT '',
               regenerated INTEGER NOT NULL DEFAULT 0,
               channels TEXT NOT NULL DEFAULT '[]'
           )"""
    )
    conn.execute("CREATE TABLE IF NOT EXISTS daily_stats (day TEXT PRIMARY KEY, data TEXT NOT NULL)")
    return conn


def save_daily_stats(day: str, stats: dict) -> None:
    """Keep one row of end-of-day numbers (focus minutes, tasks...) so tomorrow's briefing can recap them."""
    try:
        with _lock:
            conn = _connect()
            try:
                conn.execute("INSERT OR REPLACE INTO daily_stats (day, data) VALUES (?, ?)",
                             (day, json.dumps(stats)))
                conn.commit()
            finally:
                conn.close()
    except Exception as e:
        print(f"[DigestStore] save_daily_stats failed: {e}")


def get_daily_stats(day: str) -> dict:
    try:
        with _lock:
            conn = _connect()
            try:
                row = conn.execute("SELECT data FROM daily_stats WHERE day=?", (day,)).fetchone()
                return json.loads(row[0]) if row else {}
            finally:
                conn.close()
    except Exception as e:
        print(f"[DigestStore] get_daily_stats failed: {e}")
        return {}


def _row(r) -> DigestArtifact:
    return DigestArtifact(id=r[0], kind=r[1], created_at=r[2], text=r[3], sources=json.loads(r[4]),
                          model=r[5], score=r[6], feedback=r[7], regenerated=bool(r[8]),
                          channels=json.loads(r[9]))


_COLS = "id, kind, created_at, text, sources, model, score, feedback, regenerated, channels"


def save(artifact: DigestArtifact) -> Optional[int]:
    """Persist an artifact; returns its id, or None if the store is unavailable (never raises)."""
    try:
        artifact.created_at = artifact.created_at or datetime.datetime.now().isoformat(timespec="seconds")
        with _lock:
            conn = _connect()
            try:
                cur = conn.execute(
                    "INSERT INTO digests (kind, created_at, text, sources, model, score, feedback, regenerated, channels)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (artifact.kind, artifact.created_at, artifact.text, json.dumps(artifact.sources),
                     artifact.model, artifact.score, artifact.feedback, int(artifact.regenerated),
                     json.dumps(artifact.channels)),
                )
                conn.commit()
                artifact.id = cur.lastrowid
                return artifact.id
            finally:
                conn.close()
    except Exception as e:
        print(f"[DigestStore] Save failed: {e}")
        return None


def mark_delivered(digest_id: Optional[int], channel: str) -> None:
    """Record that a saved digest reached a channel (voice, telegram, log, ...)."""
    if digest_id is None:
        return
    try:
        with _lock:
            conn = _connect()
            try:
                row = conn.execute("SELECT channels FROM digests WHERE id=?", (digest_id,)).fetchone()
                if row:
                    chans = json.loads(row[0])
                    if channel not in chans:
                        chans.append(channel)
                        conn.execute("UPDATE digests SET channels=? WHERE id=?", (json.dumps(chans), digest_id))
                        conn.commit()
            finally:
                conn.close()
    except Exception as e:
        print(f"[DigestStore] mark_delivered failed: {e}")


def latest(kind: Optional[str] = None) -> Optional[DigestArtifact]:
    items = history(kind, limit=1)
    return items[0] if items else None


def history(kind: Optional[str] = None, limit: int = 10) -> List[DigestArtifact]:
    try:
        with _lock:
            conn = _connect()
            try:
                if kind:
                    rows = conn.execute(f"SELECT {_COLS} FROM digests WHERE kind=? ORDER BY id DESC LIMIT ?",
                                        (kind, limit)).fetchall()
                else:
                    rows = conn.execute(f"SELECT {_COLS} FROM digests ORDER BY id DESC LIMIT ?",
                                        (limit,)).fetchall()
                return [_row(r) for r in rows]
            finally:
                conn.close()
    except Exception as e:
        print(f"[DigestStore] Read failed: {e}")
        return []


# ── evaluator ──

_JUDGE_SYSTEM = (
    "You are a strict quality judge for a short spoken briefing or report. Score the DRAFT from 0 to 10 against "
    "the COLLECTED DATA it was written from. Deduct points for: any fact not present in the data "
    "(hallucination), omitting a source that has data, wrong ordering (most important first), "
    "markdown/emoji/bullets/headers, filler or offers of help, and exceeding 200 words. "
    'Reply with ONLY JSON: {"score": <number 0-10>, "feedback": "<one short sentence on what to fix>"}'
)


def evaluate(text: str, collected: str, complete: Callable[[list], str]) -> Tuple[Optional[float], str]:
    """Grade a draft. `complete(messages) -> str` is any chat function. Returns (score, feedback),
    or (None, "") if the judge fails, so callers can simply skip the quality gate."""
    try:
        raw = complete([
            {"role": "system", "content": _JUDGE_SYSTEM},
            {"role": "user", "content": f"<collected_data>\n{collected}\n</collected_data>\n\n<draft>\n{text}\n</draft>"},
        ])
        return parse_verdict(raw)
    except Exception as e:
        print(f"[DigestStore] Evaluator failed (ignored): {e}")
        return None, ""


def parse_verdict(raw: str) -> Tuple[Optional[float], str]:
    """Pull {"score", "feedback"} out of a model reply, tolerating code fences and prose."""
    if not raw:
        return None, ""
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            score = max(0.0, min(10.0, float(data["score"])))
            return score, str(data.get("feedback", "")).strip()[:300]
        except Exception:
            pass
    m = re.search(r'"?score"?\s*[:=]\s*(\d+(?:\.\d+)?)', raw)
    if m:
        return max(0.0, min(10.0, float(m.group(1)))), ""
    return None, ""


def as_dict(artifact: DigestArtifact) -> dict:
    return asdict(artifact)
