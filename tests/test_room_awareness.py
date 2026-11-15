import json

import numpy as np
import pytest

import shared
import people_engine
import room_awareness
import llm_engine


def _vec(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    return v / np.linalg.norm(v)


def _near(v: np.ndarray, seed: int, noise: float = 0.15) -> np.ndarray:
    """Same person, different frame: the original vector plus a little noise."""
    n = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    out = v + noise * n / np.linalg.norm(n)
    return out / np.linalg.norm(out)


OWNER = _vec(1)
BROTHER = _vec(2)
STRANGER = _vec(3)


@pytest.fixture
def gallery(tmp_path, monkeypatch):
    owner_file = tmp_path / "authorized_face.json"
    owner_file.write_text(json.dumps({"face_vector": OWNER.tolist()}))
    monkeypatch.setattr(people_engine, "OWNER_FILE", str(owner_file))
    monkeypatch.setattr(people_engine, "PEOPLE_DIR", str(tmp_path / "people"))
    monkeypatch.setattr(people_engine, "PEOPLE_FILE", str(tmp_path / "people" / "people.json"))
    monkeypatch.setattr(people_engine, "_loaded", False)
    monkeypatch.setattr(people_engine, "_owner_vectors", [])
    monkeypatch.setattr(people_engine, "_people", [])
    monkeypatch.setattr(people_engine, "_guests", {})
    return tmp_path


@pytest.fixture
def room(gallery, monkeypatch):
    monkeypatch.setattr(room_awareness, "_present", {})
    monkeypatch.setattr(room_awareness, "_last_greeted", {})
    monkeypatch.setattr(room_awareness, "_last_comment_at", 0.0)
    monkeypatch.setattr(room_awareness, "_pending_intro", None)
    monkeypatch.setattr(room_awareness, "_observations", room_awareness.deque(maxlen=30))
    monkeypatch.setattr(room_awareness, "_remember", lambda text, ts, store=True: room_awareness._observations.append((ts, text)))
    monkeypatch.setenv("ALFRED_SCENE_VISION", "false")
    monkeypatch.setattr(shared, "alfred_halted", False)
    monkeypatch.setattr(shared, "omega_active", False)
    reactions = []
    monkeypatch.setattr(room_awareness, "_react", lambda due, frame, now: reactions.append([p for _k, p in due]))

    class _Thread:
        def __init__(self, target, args=(), **_kw):
            self._run = lambda: target(*args)

        def start(self):
            self._run()

    monkeypatch.setattr(room_awareness.threading, "Thread", _Thread)
    return reactions


FRAME = np.zeros((480, 640, 3), dtype=np.uint8)


def _see(*vectors):
    room_awareness.observe(FRAME, [people_engine.identify(v) for v in vectors])


# ── people_engine ──

def test_owner_is_recognised_across_frames(gallery):
    assert people_engine.identify(_near(OWNER, 10))["kind"] == "owner"


def test_stranger_keeps_one_guest_id_while_in_the_room(gallery):
    first = people_engine.identify(_near(STRANGER, 11))
    again = people_engine.identify(_near(STRANGER, 12))
    assert first["kind"] == "guest"
    assert again["key"] == first["key"]
    assert people_engine.identify(_near(BROTHER, 13))["key"] != first["key"]


def test_enrolled_guest_is_recognised_by_name_and_saved(gallery):
    g = people_engine.identify(_near(BROTHER, 14))
    assert people_engine.enroll_guest(g["key"], "rohan", "brother")
    who = people_engine.identify(_near(BROTHER, 15))
    assert (who["kind"], who["name"], who["relation"]) == ("known", "Rohan", "brother")
    saved = json.loads((gallery / "people" / "people.json").read_text())
    assert saved["people"][0]["name"] == "Rohan"


def test_forget_person(gallery):
    g = people_engine.identify(_near(BROTHER, 16))
    people_engine.enroll_guest(g["key"], "Rohan", "brother")
    assert people_engine.forget_person("rohan")
    assert people_engine.identify(_near(BROTHER, 17))["kind"] == "guest"


# ── room_awareness ──

def test_guest_arrival_needs_two_sightings_and_triggers_one_comment(room):
    _see(_near(OWNER, 20), _near(STRANGER, 21))
    assert room == []                      # one sighting could be a blur
    _see(_near(OWNER, 22), _near(STRANGER, 23))
    assert len(room) == 1 and room[0][0]["kind"] == "guest"
    _see(_near(OWNER, 24), _near(STRANGER, 25))
    assert len(room) == 1                  # still in the room: no repeat


def test_no_comment_when_owner_is_away(room):
    for i in range(3):
        _see(_near(STRANGER, 30 + i))
    assert room == []


def test_no_comment_during_focus_mode(room, monkeypatch):
    monkeypatch.setattr(shared, "omega_active", True)
    for i in range(3):
        _see(_near(OWNER, 40 + i), _near(STRANGER, 50 + i))
    assert room == []


def test_comments_can_be_turned_off(room, monkeypatch):
    monkeypatch.setenv("ALFRED_ROOM_COMMENTS", "false")
    for i in range(3):
        _see(_near(OWNER, 60 + i), _near(STRANGER, 70 + i))
    assert room == []


def test_introduction_names_the_guest_and_shows_in_context(room):
    for i in range(2):
        _see(_near(OWNER, 80 + i), _near(BROTHER, 90 + i))
    assert room_awareness.has_unintroduced_guest()
    reply = room_awareness.introduce("rohan", "brother")
    assert reply and "Rohan" in reply
    summary = room_awareness.context_summary()
    assert "Rohan" in summary and "brother" in summary
    assert not room_awareness.has_unintroduced_guest()


def test_departure_is_noticed(room, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(room_awareness.time, "time", lambda: t[0])
    g = people_engine.identify(_near(BROTHER, 100))
    people_engine.enroll_guest(g["key"], "Rohan", "brother")
    for i in range(2):
        _see(_near(OWNER, 101 + i), _near(BROTHER, 103 + i))
    t[0] += room_awareness.LEAVE_AFTER_SECONDS + 5
    _see(_near(OWNER, 105))
    texts = [text for _ts, text in room_awareness._observations]
    assert any("Rohan" in x and "left" in x for x in texts)


def test_lone_unmatched_face_is_never_treated_as_a_guest(room):
    """The owner at a bad angle fails to match: no greeting, no intro target, nothing in the context."""
    for i in range(2):
        _see(_near(OWNER, 110 + i))
    for i in range(3):
        _see(_near(STRANGER, 120 + i))             # alone in frame; the owner entry is still "present"
    assert room == []
    assert not room_awareness.has_unintroduced_guest()
    assert room_awareness.introduce("kabir", "friend") is None
    assert people_engine.list_people() == []
    assert "unfamiliar" not in room_awareness.context_summary()


def test_similar_scene_descriptions_are_not_stored_twice():
    a = "One person is sitting at a desk looking at a laptop screen."
    assert room_awareness._similar(a, "One person is sitting at a desk, looking at a laptop.")
    assert not room_awareness._similar(a, "Two people are eating pizza on the sofa and laughing.")
    assert not room_awareness._similar(a, "")


# ── llm_engine introduction routing ──

class _T:
    def __init__(self, prompt):
        self.prompt = prompt
        self.lower = prompt.lower()


@pytest.mark.parametrize("prompt,name,rel", [
    ("This is my brother Rohan.", "Rohan", "brother"),
    ("Alfred, meet my friend kabir", "kabir", "friend"),
    ("say hi to Priya", "Priya", None),
    ("Her name is Ananya", "Ananya", None),
])
def test_intro_phrases_match_when_a_guest_is_present(prompt, name, rel, monkeypatch):
    monkeypatch.setattr(room_awareness, "has_unintroduced_guest", lambda: True)
    m = llm_engine._match_intro(_T(prompt))
    assert m and m.group("name") == name
    assert (m.groupdict().get("rel") or None) == (rel and rel)


@pytest.mark.parametrize("prompt", ["this is great", "this is my friend", "that is so cool", "this is it"])
def test_ordinary_sentences_are_not_introductions(prompt, monkeypatch):
    monkeypatch.setattr(room_awareness, "has_unintroduced_guest", lambda: True)
    assert not llm_engine._match_intro(_T(prompt))


def test_intro_ignored_when_nobody_new_is_here(monkeypatch):
    monkeypatch.setattr(room_awareness, "has_unintroduced_guest", lambda: False)
    assert not llm_engine._match_intro(_T("This is my brother Rohan"))


# ── reasoning-model safety in shared ──

def test_reasoning_models_get_low_effort_and_a_token_floor():
    calls = []

    class _Inner:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    calls.append(kw)

    client = shared._BrainClient(_Inner)
    client.chat.completions.create(model="openai/gpt-oss-20b", messages=[], max_tokens=5)
    client.chat.completions.create(model="llama-3.3-70b-versatile", messages=[], max_tokens=5)
    assert calls[0]["reasoning_effort"] == shared.REASONING_EFFORT
    assert calls[0]["max_tokens"] >= 96
    assert "reasoning_effort" not in calls[1] and calls[1]["max_tokens"] == 5
