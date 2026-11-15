"""
People Engine: who is in front of the camera.
=============================================

A small face gallery on top of the SFace embeddings security_engine already
computes:

  * the owner, from authorized_face.json (enroll_face.py)
  * people the owner has introduced ("Alfred, this is my brother Rohan"),
    stored in Alfred_Workspace/people/people.json with name and relation
  * unfamiliar faces, clustered for this session only so the same stranger
    keeps one id ("guest-1") while they are in the room. Nothing about them
    is written to disk unless the owner introduces them.
"""

import json
import os
import threading
import time
from datetime import datetime

import numpy as np

_DIR = os.path.dirname(os.path.abspath(__file__))
OWNER_FILE = os.path.join(_DIR, "authorized_face.json")
PEOPLE_DIR = os.path.join(_DIR, "Alfred_Workspace", "people")
PEOPLE_FILE = os.path.join(PEOPLE_DIR, "people.json")

# SFace cosine scores. OpenCV recommends 0.363 for "same person"; the owner keeps
# security_engine's historical, more forgiving threshold.
OWNER_THRESHOLD = 0.25
KNOWN_THRESHOLD = 0.36
GUEST_THRESHOLD = 0.36
MAX_VECTORS_PER_PERSON = 8   # a few angles/lighting conditions per person
GUEST_TTL_SECONDS = 2 * 3600 # forget unfamiliar faces a couple of hours after they leave

_lock = threading.RLock()
_owner_vectors = []          # list[np.ndarray(128,)]
_people = []                 # [{"name", "relation", "vectors": [list], "added_at", "last_seen", "times_seen"}]
_guests = {}                 # guest_id -> {"vectors": [np.ndarray], "first_seen", "last_seen"}
_guest_counter = 0
_loaded = False


def _norm(v) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32).reshape(-1)
    n = np.linalg.norm(a)
    return a / n if n > 0 else a


def _best_score(vec: np.ndarray, gallery) -> float:
    if not gallery:
        return -1.0
    return max(float(np.dot(vec, g)) for g in gallery)


def _load():
    global _loaded, _owner_vectors, _people
    with _lock:
        if _loaded:
            return
        _loaded = True
        try:
            with open(OWNER_FILE, "r") as f:
                v = json.load(f).get("face_vector")
            if v:
                _owner_vectors = [_norm(v)]
        except Exception:
            _owner_vectors = []
        try:
            with open(PEOPLE_FILE, "r", encoding="utf-8") as f:
                _people = json.load(f).get("people", [])
        except FileNotFoundError:
            _people = []
        except Exception as e:
            print(f"[People] Could not read {PEOPLE_FILE}: {e}")
            _people = []


def _save():
    os.makedirs(PEOPLE_DIR, exist_ok=True)
    tmp = PEOPLE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"people": _people}, f, indent=1)
    os.replace(tmp, PEOPLE_FILE)


def owner_enrolled() -> bool:
    _load()
    return bool(_owner_vectors)


def identify(feature) -> dict:
    """
    Match one SFace feature vector.

    Returns {"kind": "owner"|"known"|"guest", "key", "name", "relation", "score"}.
    Unfamiliar faces are assigned a stable session guest id.
    """
    global _guest_counter
    _load()
    vec = _norm(feature)
    now = time.time()
    with _lock:
        owner_score = _best_score(vec, _owner_vectors)
        best_person, best_score = None, -1.0
        for p in _people:
            s = _best_score(vec, [_norm(x) for x in p.get("vectors", [])])
            if s > best_score:
                best_person, best_score = p, s

        # Pick whichever gallery matches best, each against its own threshold
        if owner_score >= OWNER_THRESHOLD and owner_score >= best_score:
            return {"kind": "owner", "key": "owner", "name": None, "relation": "owner", "score": owner_score}
        if best_person is not None and best_score >= KNOWN_THRESHOLD:
            return {
                "kind": "known",
                "key": f"person:{best_person['name'].lower()}",
                "name": best_person["name"],
                "relation": best_person.get("relation", ""),
                "score": best_score,
            }

        # Unfamiliar: reuse a session guest id if we've seen this face before
        for gid, g in list(_guests.items()):
            if now - g["last_seen"] > GUEST_TTL_SECONDS:
                del _guests[gid]
        best_gid, best_g = None, -1.0
        for gid, g in _guests.items():
            s = _best_score(vec, g["vectors"])
            if s > best_g:
                best_gid, best_g = gid, s
        if best_gid is not None and best_g >= GUEST_THRESHOLD:
            g = _guests[best_gid]
            g["last_seen"] = now
            if len(g["vectors"]) < MAX_VECTORS_PER_PERSON:
                g["vectors"].append(vec)
            return {"kind": "guest", "key": best_gid, "name": None, "relation": "", "score": best_g}

        _guest_counter += 1
        gid = f"guest-{_guest_counter}"
        _guests[gid] = {"vectors": [vec], "first_seen": now, "last_seen": now}
        return {"kind": "guest", "key": gid, "name": None, "relation": "", "score": 0.0}


def note_seen(key: str):
    """Bump last_seen/times_seen for a known person (called once per visit, not per frame)."""
    if not key.startswith("person:"):
        return
    name = key.split(":", 1)[1]
    with _lock:
        for p in _people:
            if p["name"].lower() == name:
                p["last_seen"] = datetime.now().isoformat(timespec="seconds")
                p["times_seen"] = int(p.get("times_seen", 0)) + 1
                try:
                    _save()
                except Exception as e:
                    print(f"[People] Save failed: {e}")
                return


def get_person(name: str):
    _load()
    with _lock:
        for p in _people:
            if p["name"].lower() == name.lower():
                return dict(p, vectors=None)
    return None


def list_people() -> list:
    _load()
    with _lock:
        return [{k: v for k, v in p.items() if k != "vectors"} for p in _people]


def enroll_guest(guest_key: str, name: str, relation: str = "") -> bool:
    """Turn a session guest into a remembered person (owner said who they are)."""
    _load()
    name = name.strip().title()
    with _lock:
        g = _guests.pop(guest_key, None)
        if not g:
            return False
        vectors = [v.tolist() for v in g["vectors"][:MAX_VECTORS_PER_PERSON]]
        for p in _people:
            if p["name"].lower() == name.lower():
                p["vectors"] = (p.get("vectors", []) + vectors)[-MAX_VECTORS_PER_PERSON:]
                if relation:
                    p["relation"] = relation
                break
        else:
            _people.append({
                "name": name,
                "relation": relation,
                "vectors": vectors,
                "added_at": datetime.now().isoformat(timespec="seconds"),
                "last_seen": datetime.now().isoformat(timespec="seconds"),
                "times_seen": 1,
            })
        _save()
    print(f"[People] Remembered {name} ({relation or 'no relation given'}).")
    return True


def forget_person(name: str) -> bool:
    _load()
    with _lock:
        before = len(_people)
        _people[:] = [p for p in _people if p["name"].lower() != name.strip().lower()]
        if len(_people) == before:
            return False
        _save()
    return True
