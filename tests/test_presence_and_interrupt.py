"""Talking over him, knowing who the words are for, and replies that know the situation."""
import json
import sys
import time
import types

import pytest

import shared
import barge_in_engine as b
import directed_speech_engine as d


# ── interruption ──

@pytest.mark.parametrize("phrase,command", [
    ("stop", ""),
    ("Jarvis, stop.", ""),
    ("[voice energy cutoff]", ""),
    ("wait, Jarvis, what about tomorrow?", "what about tomorrow?"),
    ("No no, play the other one", "play the other one"),
    ("hold on. Actually, remind me at six instead", "remind me at six instead"),
    ("stopwatch for ten minutes please", "stopwatch for ten minutes please"),   # "stop" inside a word is not a stop
    ("", ""),
])
def test_command_inside_an_interruption(phrase, command):
    assert b.command_from_interruption(phrase) == command


def _run_worker(monkeypatch, partials, frames_after=(), transcript="", cancelling=True, voice=True, self_echo=False, look=None, his=""):
    """Run the barge-in worker against a scripted recogniser and microphone."""
    import aec_engine
    import voice_engine

    state = {"stopped": 0, "speaking": True, "reads": 0}
    script = iter(partials)
    after = iter(frames_after)
    loud, quiet = b"\x00\x20" * b._FRAME, b"\x02\x00" * b._FRAME      # rms 8192 / 2

    class Stream:
        closed = False

        def get_read_available(self):
            return 0

        def read(self, n, exception_on_overflow=False):
            state["reads"] += 1
            if state["stopped"] or state["paused"] > state["resumed"]:      # he is silent: only the room is left
                return loud if next(after, "quiet") == "loud" else quiet
            return b"\x00\x04" * n      # rms 1024: a normal speaking voice, not a shout

        def stop_stream(self):
            pass

        def close(self):
            pass

    class Rec:
        def __init__(self, *a):
            pass

        def SetWords(self, _):
            pass

        def Reset(self):
            pass

        def AcceptWaveform(self, _):
            return False

        def PartialResult(self):
            try:
                return json.dumps({"partial": next(script)})
            except StopIteration:
                b._stop_monitoring_flag.set()
                return json.dumps({"partial": ""})

    class Gate:
        floor, margin, min_rms = 100.0, 3.0, 300.0

        def feed(self, _):
            pass

        def voice_present(self):
            return voice

    def stop():
        state["stopped"] += 1
        state["speaking"] = False

    b._stop_monitoring_flag.clear()
    b._interrupted_event.clear()
    b._capture_done.set()
    monkeypatch.setattr(b, "_last_interruption_phrase", "")
    monkeypatch.setattr(b, "SPEECH_BARGE_IN", True)
    monkeypatch.setattr(b, "_open_mic", lambda: (Stream(), None))
    monkeypatch.setattr(b, "_speech_detector", lambda: None)        # the fake mic has loudness, not a voice
    monkeypatch.setattr(b, "_get_vosk_model", lambda: object())
    monkeypatch.setattr(b, "_transcribe", lambda pcm: transcript)
    monkeypatch.setattr(b, "_look", lambda pcm: look if look is not None else transcript or partials[-1])
    monkeypatch.setattr(aec_engine, "output_is_bluetooth", lambda: not cancelling)
    monkeypatch.setattr(voice_engine, "recently_spoken", lambda: his)
    monkeypatch.setitem(sys.modules, "vosk", types.SimpleNamespace(KaldiRecognizer=Rec))
    monkeypatch.setattr(aec_engine, "InterruptGate", Gate)
    monkeypatch.setattr(aec_engine, "is_cancelling", lambda: cancelling)
    monkeypatch.setattr(voice_engine, "is_speaking", lambda: state["speaking"] or not state["stopped"])
    monkeypatch.setattr(voice_engine, "is_self_echo", self_echo if callable(self_echo) else lambda t: self_echo)
    state.update(paused=0, resumed=0)
    monkeypatch.setattr(voice_engine, "pause_speaking", lambda: state.update(paused=state["paused"] + 1))
    monkeypatch.setattr(voice_engine, "resume_speaking", lambda: state.update(resumed=state["resumed"] + 1))
    monkeypatch.setattr(voice_engine, "is_paused", lambda: False)
    monkeypatch.setattr(voice_engine, "stop_speaking", stop)
    monkeypatch.setattr(shared, "push_state", lambda s: None)
    monkeypatch.setattr(shared, "push_pause_state", lambda p: None)
    b._barge_in_worker()
    return state


def test_just_talking_over_him_stops_him_and_keeps_the_whole_sentence(monkeypatch):
    state = _run_worker(monkeypatch, ["", "what", "what about", "what about tomorrow"],
                        frames_after=["loud", "loud", "loud"], transcript="What about tomorrow's weather instead?")
    assert state["stopped"] == 1
    assert b.was_interrupted()
    # the first three words triggered it; the command is everything that was said
    assert b.get_last_interruption_phrase() == "What about tomorrow's weather instead?"
    assert b.command_from_interruption(b.get_last_interruption_phrase()) == "What about tomorrow's weather instead?"


def test_mishearing_his_own_voice_does_not_even_make_him_pause(monkeypatch):
    """22 Dec: "Good evening, Master Mihir" came back as 'most of the', and the briefing ended there."""
    state = _run_worker(monkeypatch, ["", "most of the", "", ""], transcript="Good evening, master me.",
                        self_echo=lambda t: t.startswith("Good evening"))
    assert (state["stopped"], state["paused"], state["resumed"]) == (0, 0, 0)
    assert not b.was_interrupted()


def test_through_a_loudspeaker_his_own_voice_never_stops_him(monkeypatch):
    """22 Dec, Bluetooth speaker: four pauses of 2-6 s in one briefing, each to check on himself."""
    his = "Good evening, Master Mihir. There are no events scheduled for today."
    for look in ("good evening master mene", "have events scheduled for today", "world news world news", ""):
        state = _run_worker(monkeypatch, ["", "good evening must", "hey have a when", "stop have events", "", ""], cancelling=False, look=look, his=his)
        assert (state["stopped"], state["paused"]) == (0, 0)


def test_through_a_loudspeaker_a_stop_word_he_did_not_say_himself_stops_him(monkeypatch):
    talk = {"cancelling": False, "look": "events scheduled stop for today"}
    assert _run_worker(monkeypatch, ["events", "stop for"], his="There are no events scheduled for today.", **talk)["stopped"] == 1
    assert _run_worker(monkeypatch, ["events", "stop for"], his="Your bus stop is near.", **talk)["stopped"] == 0


@pytest.mark.parametrize("transcript", ["", "bro pass me the charger"])
def test_noise_and_talk_in_the_room_do_not_end_his_sentence(monkeypatch, transcript):
    state = _run_worker(monkeypatch, ["", "and the bring this", ""], transcript=transcript)
    assert (state["stopped"], state["paused"]) == (0, state["resumed"])


def test_he_still_stops_when_transcription_is_down(monkeypatch):
    state = _run_worker(monkeypatch, ["what about tomorrow"], transcript=None)
    assert state["stopped"] == 1
    assert b.take_interruption() == "what about tomorrow"


def test_an_interruption_is_used_once(monkeypatch):
    """It used to come back as the next command for ever, thousands of times a second."""
    _run_worker(monkeypatch, ["what about tomorrow"], transcript="What about tomorrow?")
    assert b.take_interruption() == "What about tomorrow?"
    assert not b.was_interrupted()
    import pathlib
    source = (pathlib.Path(b.__file__).parent / "alfred.py").read_text(encoding="utf-8")
    assert "get_last_interruption_phrase" not in source and source.count("take_interruption()") == source.count("was_interrupted():")


def test_they_does_not_contain_the_stop_word_hey(monkeypatch):
    assert _run_worker(monkeypatch, ["they said"])["stopped"] == 0


def test_two_stray_words_do_not_interrupt(monkeypatch):
    state = _run_worker(monkeypatch, ["", "oh", "oh well", ""])
    assert state["stopped"] == 0 and not b.was_interrupted()


def test_his_own_voice_leaking_into_the_mic_does_not_interrupt(monkeypatch):
    state = _run_worker(monkeypatch, ["the sky is", "the sky is blue because"], self_echo=True)
    assert state["stopped"] == 0
    state = _run_worker(monkeypatch, ["what about tomorrow then"], voice=False)   # words, but no voice above the echo floor
    assert state["stopped"] == 0


def test_talking_to_someone_else_does_not_interrupt(monkeypatch):
    state = _run_worker(monkeypatch, ["bro pass me the", "bro pass me the charger"])
    assert state["stopped"] == 0


def test_a_stop_word_still_stops_him_at_once(monkeypatch):
    state = _run_worker(monkeypatch, ["", "stop"], transcript="Stop.")
    assert state["stopped"] == 1
    assert b.command_from_interruption(b.get_last_interruption_phrase()) == ""


def test_keywords_only_mode_ignores_plain_speech(monkeypatch):
    import aec_engine  # noqa: F401  (imported by the worker)
    orig = _run_worker

    def run():
        return orig(monkeypatch, ["what about tomorrow then"])
    monkeypatch.setattr(b, "SPEECH_BARGE_IN", False)
    # _run_worker switches speech mode on; switch it back off just before the worker runs
    real_worker = b._barge_in_worker

    def worker():
        b.SPEECH_BARGE_IN = False
        real_worker()
    monkeypatch.setattr(b, "_barge_in_worker", worker)
    assert run()["stopped"] == 0


def test_phrase_reader_waits_for_the_sentence_to_finish():
    b._interrupted_event.set()
    b._capture_done.clear()
    t0 = time.time()
    b.get_last_interruption_phrase(wait=0.2)
    assert 0.15 <= time.time() - t0 < 1.0
    b._capture_done.set()
    b._interrupted_event.clear()


# ── who the words are for ──

@pytest.fixture
def room(monkeypatch):
    import room_awareness
    import voice_engine
    state = types.SimpleNamespace(others=[])
    monkeypatch.setattr(room_awareness, "others_present", lambda: state.others)
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda t: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: 0.0)
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_study_confirmation", False, raising=False)
    monkeypatch.setattr(shared, "face_present", True)
    monkeypatch.setattr(shared, "user_facing_camera", True)
    return state


def test_alone_and_facing_the_screen_replies_and_requests_are_for_him(room, monkeypatch):
    import time
    import voice_engine
    # Awake and alone is not enough on its own: he may be dictating to another app or thinking aloud.
    directed, reason, _ = d.is_speech_directed("and then the build failed again so i restarted the whole thing")
    assert not directed and reason == "not_addressed_to_assistant"
    assert d.is_speech_directed("what's the weather tomorrow")[0]
    assert d.is_speech_directed("alfred i had a long day at college")[0]
    # ...but a prompt reply to what he just said is conversation, even as a plain statement
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: time.time() - 2)
    assert d.is_speech_directed("i had a long day at college")[0]
    assert not d.is_speech_directed("and then the build failed again so i restarted the whole thing")[0]


def test_with_company_only_assistant_like_speech_counts(room):
    room.others = ["Rohan (Mihir's brother)"]
    assert not d.is_speech_directed("i told you it would rain today")[0]
    assert d.is_speech_directed("what's the weather tomorrow")[0]
    assert d.is_speech_directed("play some lofi")[0]
    assert d.is_speech_directed("jarvis i told you it would rain")[0]          # named: always his


def test_turned_away_from_the_screen_is_treated_like_company(room, monkeypatch):
    monkeypatch.setattr(shared, "user_facing_camera", False)
    directed, reason, _ = d.is_speech_directed("yeah that one was really good")
    assert not directed and "turned_away" in reason


def test_out_of_camera_view_is_unknown_not_away(room, monkeypatch):
    monkeypatch.setattr(shared, "face_present", False)
    monkeypatch.setattr(shared, "user_facing_camera", False)       # what security_engine sets with no face
    # a dark room must not make him deaf: he is treated as alone and facing, not as turned away
    assert d.is_speech_directed("play some lofi")[0]
    directed, reason, _ = d.is_speech_directed("yeah that one was really good and i liked it a lot")
    assert not directed and "turned_away" not in reason


def test_quick_reply_to_what_he_just_said_counts_even_with_company(room, monkeypatch):
    import voice_engine
    room.others = ["an unfamiliar person"]
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: time.time() - 2)
    assert d.is_speech_directed("yes go ahead")[0]


@pytest.mark.parametrize("text,named", [
    ("jarvis what time is it", True),
    ("hey friday play something", True),
    ("friday, what's next", True),
    ("what's next, friday?", True),
    ("see you on friday", False),
    ("the meeting is next friday", False),
    ("my computer is so slow today", False),
    ("hey computer open notepad", True),
    ("he is my teaching assistant", False),
    ("alfredo pasta sounds good", False),
])
def test_being_called_by_name(text, named):
    assert d.names_assistant(text) is named


def test_presence_line_tells_the_model_who_is_there(room, monkeypatch):
    assert "facing the screen" in d.presence_line("Mr. Mihir")
    assert "[IGNORE]" not in d.presence_line("Mr. Mihir")
    room.others = ["Rohan (Mihir's brother)"]
    line = d.presence_line("Mr. Mihir")
    assert "Rohan" in line and "[IGNORE]" in line
    room.others = []
    monkeypatch.setattr(shared, "face_present", False)
    assert d.presence_line("Mr. Mihir") == ""                     # nothing known: say nothing


# ── replies that know the situation ──

def test_situation_block_carries_what_is_true_right_now(monkeypatch):
    import llm_engine
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(shared, "context_current_activity", "coding")
    monkeypatch.setattr(shared, "context_activity_since", time.time() - 47 * 60)
    monkeypatch.setattr(shared, "omega_active", True)
    monkeypatch.setattr(shared, "omega_phase", "focus")
    monkeypatch.setattr(shared, "omega_phase_remaining", 12 * 60)
    monkeypatch.setattr(shared, "omega_distractions", 2)
    fake = types.SimpleNamespace(_events=[{"summary": "Design review", "start": datetime.now(timezone.utc) + timedelta(minutes=18, seconds=30)}])
    monkeypatch.setitem(sys.modules, "proactive_engine", fake)
    text = llm_engine._situation_section("Mr. Mihir")
    assert "Mr. Mihir has been coding for 47 min." in text
    assert "focus, 12 min left, 2 distractions" in text
    assert "'Design review'" in text and "(in 18 min)" in text
    assert datetime.now().strftime("%A") in text


def test_chat_prompt_asks_for_specific_unpadded_replies(monkeypatch):
    import llm_engine
    prompt = llm_engine._build_chat_system_prompt("how am i doing today", "test-model")
    assert "SITUATION" in prompt and "Be specific" in prompt
    assert "Never open by restating the question" in prompt


# ── news: about what was asked, newest first, spoken as sentences ──

@pytest.mark.parametrize("said,topic", [
    ("any news on chikkamanglure", "chikkamanglure"),
    ("is there any news about chikkamagaluru today", "chikkamagaluru"),
    ("what's the news today", "world"),
    ("give me the latest headlines", "world"),
    ("latest tech news", "tech"),
    ("any local news", "local"),
    ("what's happening in bangalore", "bangalore"),
    ("tell me the news about isro launch please", "isro launch"),
    ("news", "world"),
])
def test_news_topic_is_taken_from_the_request(said, topic):
    import llm_engine
    assert llm_engine._news_topic(said) == topic


def test_misheard_and_renamed_places_resolve_to_every_spelling(monkeypatch):
    from tools import osint_tools as o
    monkeypatch.setenv("USER_CITY", "Chikkamagaluru")
    label, section, query = o.resolve_news_topic("chikkamanglure")          # as speech-to-text heard it
    assert label == "Chikkamagaluru" and section is None
    assert '"Chikkamagaluru"' in query and '"Chikmagalur"' in query
    assert o.resolve_news_topic("local")[0] == "Chikkamagaluru"
    assert o.resolve_news_topic("bangalore")[0] == "Bengaluru"
    assert o.resolve_news_topic("mangalore")[0] == "Mangaluru"              # not swallowed by the home town
    assert o.resolve_news_topic("tech")[1] is not None                      # a section, not a search
    assert o.resolve_news_topic("isro launch") == ("isro launch", None, "isro launch")


def test_search_results_are_recent_first_deduplicated_and_labelled(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from tools import osint_tools as o
    now = datetime.now(timezone.utc)
    feed = [
        {"title": "Old but famous story about the town", "source": "A", "published": now - timedelta(days=5)},
        {"title": "Road reopened after landslide near the ghat", "source": "B", "published": now - timedelta(hours=2)},
        {"title": "Road reopened after landslide near the ghat", "source": "C", "published": now - timedelta(hours=3)},
    ]
    urls = []
    monkeypatch.setattr(o, "_fetch_news_feed", lambda url: urls.append(url) or [dict(i) for i in feed])
    text = o.get_news("chikkamanglure")
    assert "when%3A7d" in urls[0] and "Chikmagalur" in urls[0]
    lines = text.splitlines()
    assert lines[0] == "Latest news on Chikkamagaluru (newest first):"
    assert lines[1].startswith("1. Road reopened") and "2 hours ago" in lines[1]
    assert lines[2].startswith("2. Old but famous") and len(lines) == 3      # duplicate dropped


def test_news_request_searches_the_topic_and_speaks_sentences(monkeypatch):
    import llm_engine
    from tools import osint_tools as o
    asked = []
    items = [{"title": "Jail inmates threaten superintendent", "source": "Udayavani", "age": "4 hours ago", "published": None},
             {"title": "Over 25 injured as railings give way on hill", "source": "Asianet", "age": "18 hours ago", "published": None}]
    monkeypatch.setattr(o, "get_news_items", lambda topic, limit=5: asked.append(topic) or {"label": "Chikkamagaluru", "items": items, "error": None})

    def no_model(smart=False):
        raise RuntimeError("offline")
    monkeypatch.setattr(shared, "get_brain", no_model)
    replies = []
    turn = types.SimpleNamespace(lower="any news on chikkamanglure", reply=lambda text, **kw: replies.append(text) or text)
    llm_engine._reply_news(turn)
    assert asked == ["chikkamanglure"]
    assert replies[0].startswith("The latest from Chikkamagaluru")
    assert "Jail inmates threaten superintendent." in replies[0] and "Top Headlines" not in replies[0]


def test_news_summary_with_invented_figures_is_replaced_by_the_headlines(monkeypatch):
    import llm_engine
    items = [{"title": "Over 25 injured as railings give way on hill", "source": "Asianet", "age": "18 hours ago", "published": None}]
    answer = types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="Forty people, 40 in all, were hurt."))])
    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **kw: answer)))
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (client, "m"))
    persona = types.SimpleNamespace(honorific="sir", personality_prompt="")
    out = llm_engine._spoken_news("Chikkamagaluru", items, persona)
    assert "40" not in out and "Over 25 injured" in out


# ── "you have returned" must mean you actually left ──

@pytest.fixture
def desk(monkeypatch):
    import numpy as np
    import context_engine as c
    import security_engine
    state = types.SimpleNamespace(idle=1000.0)
    monkeypatch.setattr(security_engine, "is_running", lambda: True)
    monkeypatch.setattr(security_engine, "get_latest_frame", lambda: np.zeros((2, 2, 3), dtype=np.uint8))
    monkeypatch.setattr(c, "_input_idle_seconds", lambda: state.idle)
    monkeypatch.setattr(shared, "face_present", False)
    monkeypatch.setattr(shared, "face_last_seen", 0.0)
    return state


def test_typing_means_present_whatever_the_camera_says(desk):
    import context_engine as c
    desk.idle = 5.0                                   # camera sees nobody, but keys are being pressed
    assert c._detect_presence() == "present"


def test_a_face_seen_in_the_last_minute_means_present(desk, monkeypatch):
    import context_engine as c
    monkeypatch.setattr(shared, "face_last_seen", time.time() - 40)   # looked down for 40 s, hands off the keyboard
    assert c._detect_presence() == "present"


def test_away_needs_both_no_face_and_no_input(desk, monkeypatch):
    import context_engine as c
    monkeypatch.setattr(shared, "face_last_seen", time.time() - 400)
    assert c._detect_presence() == "away"
    desk.idle = 30.0
    assert c._detect_presence() == "present"


def test_camera_off_is_unknown_not_away(desk, monkeypatch):
    import context_engine as c
    import security_engine
    monkeypatch.setattr(security_engine, "get_latest_frame", lambda: None)
    assert c._detect_presence() == "unknown"


def test_absence_is_timed_from_the_last_sign_of_you(desk, monkeypatch):
    import context_engine as c
    now = time.time()
    monkeypatch.setattr(shared, "face_last_seen", now - 200)
    desk.idle = 120.0                                  # last key press 2 min ago, last seen 3 min 20 s ago
    assert abs(c._last_sign_of_presence(now) - (now - 120)) < 1


# ── several things in one breath, and "play something" ──

@pytest.mark.parametrize("said,parts", [
    ("play believer and set the volume to 40", ["play believer", "set the volume to 40"]),
    ("open notepad and chrome", ["open notepad", "open chrome"]),
    ("open chrome, play some lofi and set brightness to 60", ["open chrome", "play some lofi", "set brightness to 60"]),
    ("what's the weather and do i have any meetings today", ["what's the weather", "do i have any meetings today"]),
    ("take a screenshot then open notepad", ["take a screenshot", "open notepad"]),
    ("set a reminder to call mom in 10 minutes and also open spotify", ["set a reminder to call mom in 10 minutes", "open spotify"]),
    # one request whose words happen to contain "and"
    ("play guns and roses", None),
    ("play come and get it", None),
    ("remind me to call mom and open the gate", None),
    ("what is the difference between tcp and udp", None),
    ("i was playing football and then we went home", None),
    # one step needs the other's result: that is the agent's job
    ("find a free two hour slot this week and block it for deep work", None),
    ("check how reliance is trading and send that to kabir on whatsapp", None),
    ("check the weather in pune and if it's going to rain remind me at 3", None),
])
def test_independent_commands_are_split_and_dependent_ones_are_not(said, parts):
    import llm_engine
    assert llm_engine._split_compound(said) == parts


def test_each_part_of_a_compound_request_runs_without_the_model(monkeypatch):
    import llm_engine
    from tools import core_tools
    calls = []
    monkeypatch.setattr(core_tools, "execute_tool", lambda name, kw: calls.append((name, kw)) or f"Opened {kw['target']}.")
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: pytest.fail("the agent should not be needed"))
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: pytest.fail("the chat model should not be needed"))
    spoken = []
    reply = llm_engine.generate_response("open notepad and chrome", tts_callback=spoken.append)
    assert calls == [("open_item", {"target": "notepad"}), ("open_item", {"target": "chrome"})]
    assert "notepad" in reply and "chrome" in reply and len(spoken) == 2


@pytest.mark.parametrize("query,expected", [
    ("something", ("generic", "")),
    ("something nice for me", ("generic", "")),
    ("me something", ("generic", "")),
    ("any good song please", ("generic", "")),
    ("anything on spotify", ("generic", "")),
    ("something relaxing", ("search", "relaxing music")),
    ("something to focus", ("search", "focus music")),
    ("something by arijit singh", ("search", "arijit singh")),
    ("some lofi", ("search", "lofi")),
    ("believer", ("search", "believer")),
    ("something just like this", ("search", "something just like this")),   # a real song
    ("something in the way", ("search", "something in the way")),           # another
])
def test_play_something_is_not_a_song_called_something(query, expected):
    from tools import core_tools
    assert core_tools.interpret_music_request(query) == expected


def test_agent_reports_the_work_when_the_model_gives_out_at_the_end():
    import agent_brain
    said = []
    speaker = types.SimpleNamespace(say=said.append)
    persona = types.SimpleNamespace(honorific="sir")
    done = {("spotify_pause", "{}"): "Playback paused.", ("get_battery_status", "{}"): "Battery 64%, not charging."}
    text = agent_brain._report_without_model(done, persona, speaker)
    assert text == "Done, sir. Playback paused. Battery 64%, not charging." and said == [text]
