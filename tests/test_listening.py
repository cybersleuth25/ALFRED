import time

import pytest

import voice_engine as ve


@pytest.fixture
def said(monkeypatch):
    """Pretend Alfred finished saying `text` `ago` seconds ago."""
    def _say(text, ago=3.0, speaking=False):
        monkeypatch.setattr(ve, "_recent_spoken", ve.deque(maxlen=4))
        ve._note_spoken(text)
        monkeypatch.setattr(ve, "_last_spoken_time", time.time() - ago)
        if speaking:
            ve._is_speaking.set()
        else:
            ve._is_speaking.clear()
    yield _say
    ve._is_speaking.clear()


@pytest.mark.parametrize("alfred,user", [
    ("Shall I book it for you, sir?", "yes book it"),
    ("I know you have a test tomorrow, sir.", "no"),
    ("Would you like me to play something now?", "yes please"),
    ("Your meeting is at four this afternoon.", "move the meeting to five"),
    ("Done, sir. Anything else?", "okay thanks"),
])
def test_real_replies_after_he_finishes_are_kept(said, alfred, user):
    said(alfred, ago=3.0)
    assert not ve.is_self_echo(user)


@pytest.mark.parametrize("alfred,heard", [
    ("Your meeting with Professor Rao is at four this afternoon.", "meeting with professor rao is at four"),
    ("Certainly, sir. Playing your focus playlist on Spotify now.", "playing your focus playlist on spotify"),
])
def test_his_own_words_replayed_are_echo(said, alfred, heard):
    said(alfred, ago=3.0)
    assert ve.is_self_echo(heard)


def test_broad_rule_while_he_is_still_talking(said):
    said("Shall I book it for you, sir?", speaking=True)
    assert ve.is_self_echo("book it for")


def test_nothing_is_echo_long_after(said):
    said("Your meeting is at four.", ago=20)
    assert not ve.is_self_echo("your meeting is at four")


def test_earlier_sentence_of_a_streamed_reply_still_counts(said):
    said("The weather in Pune is twenty seven degrees.", ago=2.0)
    ve._note_spoken("Thunderstorms are likely after four.")
    assert ve.is_self_echo("the weather in pune is twenty seven")


# ── conversation window ──

def test_window_counts_from_when_alfred_stopped_talking(monkeypatch):
    import alfred
    now = time.time()
    monkeypatch.setattr(ve, "_last_spoken_time", now - 5)      # finished a long answer 5 s ago
    ve._is_speaking.clear()
    assert not alfred._conversation_over(deadline=now - 30)   # command deadline long gone, still in conversation
    monkeypatch.setattr(ve, "_last_spoken_time", now - alfred.CONVERSATION_WINDOW - 1)
    assert alfred._conversation_over(deadline=now - 30)


def test_window_never_closes_mid_sentence(monkeypatch):
    import alfred
    monkeypatch.setattr(ve, "_last_spoken_time", 0.0)
    ve._is_speaking.set()
    try:
        assert not alfred._conversation_over(deadline=0.0)
    finally:
        ve._is_speaking.clear()


# ── speech pipeline: first audio fast, no truncated replays ──

def test_half_written_cache_folder_is_never_replayed(tmp_path):
    import voice_engine as ve
    folder = tmp_path / "abc"
    ve._begin_cache(str(folder))
    (folder / "000_000.wav").write_bytes(b"x" * 200)
    assert ve._cached_clips(str(folder)) == []           # cut off mid-synthesis: discarded
    assert list(folder.iterdir()) == []
    ve._begin_cache(str(folder))
    (folder / "000_000.wav").write_bytes(b"x" * 200)
    (folder / "001_000.wav").write_bytes(b"x" * 200)
    ve._finish_cache(str(folder))
    assert [p[-11:] for p in ve._cached_clips(str(folder))] == ["000_000.wav", "001_000.wav"]


def test_synthesis_does_not_block_the_player(tmp_path, monkeypatch):
    """Clips are emitted one sentence at a time while the event loop stays free."""
    import asyncio
    import time
    import voice_engine as ve
    monkeypatch.setattr(ve, "AUDIO_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(ve, "KOKORO_AVAILABLE", True)
    monkeypatch.setattr(ve, "TTS_ENGINE", "auto")
    ve._stop_flag.clear()

    def slow_clips(text, cache_path, index):
        time.sleep(0.2)                                    # stands in for the model
        path = f"{cache_path}/{index:03d}_000.wav"
        open(path, "wb").write(b"x" * 200)
        return [path]

    monkeypatch.setattr(ve, "_kokoro_clips", slow_clips)

    async def run():
        emitted, ticks = [], []
        t0 = time.time()

        async def emit(path):
            emitted.append(time.time() - t0)

        async def heartbeat():
            while True:
                await asyncio.sleep(0.02)
                ticks.append(time.time())

        hb = asyncio.create_task(heartbeat())
        await ve._produce_clips("First sentence here. Second sentence here. Third one.", emit)
        hb.cancel()
        return emitted, ticks

    emitted, ticks = asyncio.run(run())
    assert len(emitted) == 3
    assert emitted[0] < emitted[-1] - 0.3                  # the first clip did not wait for the rest
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.15   # the loop kept running throughout
    # finished folder: a second run is a pure cache hit
    again, _ = asyncio.run(run())
    assert len(again) == 3 and again[-1] < 0.1


def test_long_opening_without_commas_is_split_before_a_conjunction():
    import voice_engine as ve
    text = "The capital of Australia is Canberra which was chosen as a compromise between Sydney and Melbourne."
    head, tail = ve._split_first_clause(text)
    assert head == "The capital of Australia is Canberra" and tail.startswith("which was chosen")
    assert ve._split_first_clause("Certainly, sir.") == ["Certainly, sir."]


def test_hindi_never_goes_to_kokoro_and_edge_can_be_forced(monkeypatch):
    import voice_engine as ve
    monkeypatch.setattr(ve, "KOKORO_AVAILABLE", True)
    monkeypatch.setattr(ve, "TTS_ENGINE", "auto")
    assert ve._kokoro_for("Good morning, sir.")
    assert not ve._kokoro_for("नमस्ते, आप कैसे हैं")
    monkeypatch.setattr(ve, "TTS_ENGINE", "edge")
    assert not ve._kokoro_for("Good morning, sir.")


def test_first_wake_briefing_is_reused_only_while_fresh_and_for_the_same_persona(monkeypatch):
    import types
    import briefing_engine
    import persona_engine
    built = []
    monkeypatch.setattr(briefing_engine, "_startup_ready", None)
    monkeypatch.setattr(briefing_engine, "generate_startup_briefing", lambda u: built.append(u) or f"briefing {len(built)}")
    who = types.SimpleNamespace(name="alfred")
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: who)
    assert briefing_engine.startup_briefing("Mihir") == "briefing 1"
    assert briefing_engine.startup_briefing("Mihir") == "briefing 1"      # built at boot, reused at wake
    who.name = "friday"
    assert briefing_engine.startup_briefing("Mihir") == "briefing 2"      # written in another voice: rebuilt
    made_at, *rest = briefing_engine._startup_ready
    monkeypatch.setattr(briefing_engine, "_startup_ready", (made_at - briefing_engine.STARTUP_BRIEFING_MAX_AGE - 1, *rest))
    assert briefing_engine.startup_briefing("Mihir") == "briefing 3"      # stale: rebuilt


# ── Edge voice: hedged opening clip, instant wake acknowledgement, Jarvis persona ──

def test_opening_clip_takes_the_faster_of_two_requests(tmp_path, monkeypatch):
    import asyncio
    import voice_engine as ve
    calls = []

    async def fake_edge(text, path):
        calls.append(path)
        await asyncio.sleep(0.3 if path.endswith(".a.part") else 0.02)   # "a" is the slow one
        open(path, "wb").write(b"b" * 200 if path.endswith(".b.part") else b"a" * 200)
        return True

    monkeypatch.setattr(ve, "_edge_clip", fake_edge)
    target = str(tmp_path / "000.mp3")
    assert asyncio.run(ve._edge_clip_hedged("Certainly, sir.", target))
    assert len(calls) == 2
    assert open(target, "rb").read() == b"b" * 200                        # the fast answer won
    assert sorted(f.name for f in tmp_path.iterdir()) == ["000.mp3"]      # nothing left behind


def test_opening_clip_survives_one_failed_request(tmp_path, monkeypatch):
    import asyncio
    import voice_engine as ve

    async def fake_edge(text, path):
        if path.endswith(".b.part"):
            return False                                                  # failed fast
        await asyncio.sleep(0.05)
        open(path, "wb").write(b"a" * 200)
        return True

    monkeypatch.setattr(ve, "_edge_clip", fake_edge)
    target = str(tmp_path / "000.mp3")
    assert asyncio.run(ve._edge_clip_hedged("Certainly, sir.", target))
    assert open(target, "rb").read() == b"a" * 200


def test_only_the_first_clip_of_an_utterance_is_hedged(tmp_path, monkeypatch):
    import asyncio
    import voice_engine as ve
    monkeypatch.setattr(ve, "AUDIO_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(ve, "TTS_ENGINE", "edge")
    monkeypatch.setattr(ve, "EDGE_HEDGE", True)
    ve._stop_flag.clear()
    hedged, plain = [], []

    async def fake_hedged(text, path):
        hedged.append(text)
        open(path, "wb").write(b"x" * 200)
        return True

    async def fake_plain(text, path):
        plain.append(text)
        open(path, "wb").write(b"x" * 200)
        return True

    monkeypatch.setattr(ve, "_edge_clip_hedged", fake_hedged)
    monkeypatch.setattr(ve, "_edge_clip", fake_plain)

    async def run():
        async def emit(_p):
            return None
        await ve._produce_clips("One here. Two here. Three here.", emit)

    asyncio.run(run())
    assert hedged == ["One here."] and plain == ["Two here.", "Three here."]


def test_wake_acknowledgement_is_short_and_per_persona():
    import voice_engine as ve
    for name in ("alfred", "jarvis", "friday", "someone-new"):
        assert len(ve.wake_ack(name).split()) <= 5
    assert "boss" in ve.wake_ack("friday")


def test_persona_prompt_reaches_the_model_with_the_name_filled_in(monkeypatch):
    import persona_engine
    monkeypatch.setenv("ALFRED_USER_NAME", "Mihir")
    p = persona_engine.Persona({"name": "alfred", "personality_prompt": "Address the user as 'Master {name}'."})
    assert p.personality_prompt == "Address the user as 'Master Mihir'."
    monkeypatch.delenv("ALFRED_USER_NAME")
    assert "{name}" not in p.personality_prompt


def test_chat_stream_hands_over_the_opening_clause_before_the_sentence_ends():
    import types
    import llm_engine

    def chunk(text):
        return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=text))])

    tokens = ["[MOOD: calm] ", "The sky is blue, ", "because air scatters ", "short wavelengths. ", "Sunsets, ", "though, are red."]
    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(
        create=lambda **kw: iter([chunk(t) for t in tokens]))))
    spoken = []
    out = llm_engine._stream_chat_reply(client, "m", [], spoken.append)
    assert spoken[0] == "The sky is blue,"                                 # didn't wait for the full stop
    assert spoken[1] == "because air scatters short wavelengths."
    assert spoken[2] == "Sunsets, though, are red."                        # only the opening is split
    assert out == "The sky is blue, because air scatters short wavelengths. Sunsets, though, are red."


def test_chat_stream_speaks_each_sentence_as_it_completes_with_real_token_shapes():
    """The API sends "." and " Next" as separate tokens; sentences must still be handed over one by one."""
    import types
    import llm_engine

    def chunk(text):
        return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=text))])

    tokens = ["[MOOD", ": calm]", " It", " is", " Mr", ".", " Stark", "'s", " reactor", ".", " Output", " is", " 3", ".", "5", " gigawatts",
              ".", " Shall", " I", " continue", "?"]
    heard_during = []

    def create(**kw):
        for i, t in enumerate(tokens):
            heard_during.append((i, len(spoken)))
            yield chunk(t)

    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
    spoken = []
    llm_engine._stream_chat_reply(client, "m", [], spoken.append)
    assert spoken == ["It is Mr. Stark's reactor.", "Output is 3.5 gigawatts.", "Shall I continue?"]
    assert any(n > 0 for i, n in heard_during if i < len(tokens) - 4)      # speech began before the model finished


def test_control_markers_are_never_cut_into_speech():
    import llm_engine
    assert llm_engine._speakable_cut("1. ") == 0
    assert llm_engine._speakable_cut("Certainly, sir", opening=True) == 0   # comma too early to be worth a clip
    assert llm_engine._speakable_cut("Right away then, sir", opening=True) == len("Right away then, ")
    assert llm_engine._speakable_cut("Right away then, sir", opening=False) == 0
