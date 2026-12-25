"""23 December, 22:47. "Play something lofi" played a song called "Lofi Lovee". "Mute yourself" - "Very well, sir", and he
went on listening; the mute button turned off the camera and nothing else, and 13 seconds later he put a song on."""
import time
from types import SimpleNamespace

import pytest

import commands
import llm_engine
import shared
import stt_engine
import voice_engine
from tools import core_tools, music


@pytest.mark.parametrize("said, mood", [
    ("something rocky", ("rock", "")), ("some romantic", ("romantic", "")), ("lofi", ("lofi", "")), ("lo-fi beats", ("lofi", "")), ("something low fi", ("lofi", "")), ("relaxing music", ("chill", "")), ("focus music", ("focus", "")),
    ("some hindi romantic songs", ("romantic", "hindi")), ("something sad man", ("sad", "")), ("party songs", ("party", "")), ("happy songs", ("happy", "")), ("songs for the gym", ("energetic", "")), ("something lofi and chill", ("lofi", "")),
    # titles and people
    ("happy", None), ("believer", None), ("shape of you", None), ("rockstar", None), ("rockabye", None), ("love story", None), ("something just like this", None), ("something by arijit singh", None), ("sad by xxxtentacion", None),
    ("tum hi ho", None), ("we will rock you", None), ("lofi lovee", None), ("party all night", None), ("arijit singh songs", None), ("", None)])
def test_a_mood_or_a_title(said, mood):
    assert music.mood_of(said) == mood


@pytest.fixture
def spotify(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(music, "STORE", tmp_path / "music.json")
    monkeypatch.setattr(music, "last", ("", 0.0))
    monkeypatch.setattr(music, "_user_token", lambda: "t")
    monkeypatch.setattr(music, "_find", lambda s: [f"spotify:track:{s[0]}", s[0], s[1]])
    monkeypatch.setattr(music, "_start", lambda uris: started.append(uris) or True)
    monkeypatch.setattr(music, "_add_more", lambda *a: None)
    return started


@pytest.fixture
def house(monkeypatch):
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)
    monkeypatch.setattr(llm_engine, "_auto_save_memory", lambda *a: None)
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: "CHAT")
    monkeypatch.setattr(llm_engine, "_agent_path", lambda turn: "AGENT")
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, args=None, *a, **k: getattr(core_tools, name)(**(args or {})))


@pytest.mark.parametrize("said, one_of_them", [("play something lofi", "Snowman"), ("Play some romantic.", "Raabta"), ("place something rocky", "Numb"), ("play something rocky man", "Numb"), ("play lofi", "Snowman"), ("play some party", "Kala Chashma")])
def test_a_mood_is_a_queue_of_songs_that_have_it(spotify, house, said, one_of_them):
    reply = llm_engine._generate_response_unlocked(said, None)
    assert len(spotify) == 1 and len(spotify[0]) >= 12 and f"spotify:track:{one_of_them}" in spotify[0]
    assert "starting with" in reply and spotify[0][0].split(":")[-1].split(" - ")[0] in reply


def test_not_that_something_else(spotify, house):
    assert llm_engine._generate_response_unlocked("something rocky", None) in ("CHAT", "AGENT")          # out of the blue it could be about anything
    llm_engine._generate_response_unlocked("play lofi", None)
    llm_engine._generate_response_unlocked("Not a study lofi, something rocky.", None)
    llm_engine._generate_response_unlocked("change it to romantic", None)
    assert ["spotify:track:Numb" in q for q in spotify] == [False, True, False] and "spotify:track:Raabta" in spotify[2]


def test_the_same_mood_opens_with_another_song(spotify):
    for _ in range(3):
        music.play_mood("romantic")
    assert len({q[0] for q in spotify}) == 3


def test_telling_him_how_is_not_asking_for_it(spotify, house):
    reply = llm_engine._generate_response_unlocked("And I need that Spotify to work fluently. Whenever I say play something Lofi, it should play Lofi songs. When I play some romantic, it should play romantic. "
                                                   "It should not search romantic playlist and play something, you know.", None)
    assert not spotify and reply.startswith("Understood")


@pytest.mark.parametrize("said", ["I want something to eat", "give me a break", "I want to sleep", "make it simple", "I need some rest", "how about some love", "I feel like giving up"])
def test_other_talk_does_not_start_music(spotify, house, said):
    llm_engine._generate_response_unlocked(said, None)
    assert not spotify


@pytest.mark.parametrize("said, wanted", [("Mute yourself.", True), ("Alfred, mute yourself. Mute yourself.", True), ("can you stop listening to me", True), ("go on mute please", True), ("unmute yourself", False), ("unmute", False),
                                          ("When I say mute yourself, it's not muting", None), ("mute the volume", None), ("mute", None), ("unmute the sound", None), ("why did you mute yourself", None), ("don't mute yourself", None), ("I told you to mute yourself", None)])
def test_who_is_to_be_muted(said, wanted):
    assert commands.asks_for_quiet(said) is wanted


@pytest.fixture
def muted(monkeypatch):
    monkeypatch.setattr(shared, "alfred_halted", False)
    monkeypatch.setattr(voice_engine, "stop_speaking", lambda: None)


def test_muted_by_typing(house, muted):
    assert "wake up" in llm_engine._generate_response_unlocked("mute yourself", None) and shared.alfred_halted
    llm_engine._generate_response_unlocked("unmute yourself", None)
    assert not shared.alfred_halted


def test_muted_he_says_nothing(monkeypatch, muted):
    monkeypatch.setattr(voice_engine, "_speak_async", lambda t: pytest.fail("he spoke"))
    monkeypatch.setattr(voice_engine, "_speak_streamed_async", lambda *a: pytest.fail("he spoke"))
    shared.set_muted(True)
    voice_engine.speak("Hello, sir.")
    voice_engine.speak_streamed(None, "Hello, sir.")


def test_the_button_ends_the_listening_at_once(monkeypatch, muted):
    sent = []
    reads = [0]

    def read(n, exception_on_overflow=False):
        reads[0] += 1
        if reads[0] == 5:
            shared.set_muted(True)                       # in the middle of a sentence
        assert reads[0] < 8, "still reading the microphone"
        return b"\x00\x20" * n
    monkeypatch.setattr(stt_engine, "_open_ear", lambda: (SimpleNamespace(read=read), b""))
    monkeypatch.setattr(stt_engine.aec_engine, "install_playback_hook", lambda: None)
    monkeypatch.setattr(voice_engine, "is_speaking", lambda: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: 0)
    monkeypatch.setattr(stt_engine, "_transcribe_with_groq", lambda *a, **k: sent.append(1) or "play lofi")
    import speech_detector
    monkeypatch.setattr(speech_detector, "SpeechDetector", lambda: (lambda window: 0.9))
    assert stt_engine.listen_for_command() == "" and not sent


def test_muted_the_wait_ends_with_the_button(monkeypatch, muted):
    shared.set_muted(True)
    closed = []
    stream = SimpleNamespace(read=lambda n, exception_on_overflow=False: setattr(shared, "alfred_halted", False) or b"\x00\x00" * n, close=lambda: closed.append(1))
    monkeypatch.setattr(stt_engine.aec_engine, "open_plain_stream", lambda: stream)
    monkeypatch.setattr(stt_engine, "_is_called_back", lambda read: [read(10), read(10)] and True)
    monkeypatch.setattr(stt_engine, "_vosk_available", True)
    monkeypatch.setattr(stt_engine, "_vosk_model", object())
    assert stt_engine.called_while_muted() is False and closed
