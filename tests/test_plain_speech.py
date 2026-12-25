"""23 December, 21:40. "Ya proceed" - and he read out a web page, tag by tag, instead of building anything."""
import time
from types import SimpleNamespace

import pytest

import agent_brain
import directed_speech_engine
import llm_engine
import plain_speech
import shared
import voice_engine
from tools import coding_jobs, folders

PAGE = """Here\u2019s the updated JavaScript for the Tic\u2011Tac\u2011Toe page.
It replaces the old `aiMove()` function.

```html
<!DOCTYPE html>
<style>
  body { font-family: Arial, sans-serif; }
</style>
<div id="board"></div>
"""


@pytest.mark.parametrize("line", ["<!DOCTYPE html>", '<meta charset="UTF-8">', "  body { font-family: Arial; }", "const a = 1;", "function go() {", "});", "// a note",
                                  "  margin-top: 2em;", "import os from 'os';", "```js\nlet x = 1\n```"])
def test_code_is_not_said(line):
    assert plain_speech.without_code(line) == "" and voice_engine._sanitize_for_tts(line) == ""


@pytest.mark.parametrize("line", ["Your score is 3, sir; well played.", "I moved it (as you asked).", "It's 5 < 6, and 7 > 2.", "The total is x = 5", "Open settings (the gear)",
                                  "Three things: milk, eggs and bread.", "If it rains, stay in.", "Return the book by Friday.", "Aaj mausam accha hai.", "Class starts at nine.",
                                  "For you, sir, always.", "Let me see.", "From London, with love."])
def test_ordinary_words_are_left_alone(line):
    assert plain_speech.without_code(line) == line and plain_speech.code_at(line + "\n") == -1


def test_a_scrap_of_code_in_a_sentence_loses_its_punctuation():
    assert voice_engine._sanitize_for_tts("Set `margin:0 auto;` on it.") == "Set margin 0 auto on it."


def test_the_agent_never_reads_a_fence_aloud():
    said = []
    speaker = agent_brain._Speaker(said.append)
    for i in range(0, len(PAGE), 7):
        speaker.feed(PAGE[i:i + 7])
    speaker.feed("```\nThat is all, sir. ")
    speaker.flush()
    assert "<" not in " ".join(said) and "{" not in " ".join(said) and said[-1] == "That is all, sir."


# ── A yes to "shall I build it?" builds it ──

@pytest.fixture
def talk(monkeypatch, tmp_path):
    history, asked = [], []
    now = time.time()
    monkeypatch.setattr(folders, "projects", lambda: {n.lower(): tmp_path / n for n in ("Tic-Tac-Toe", "INTAZAAM", "Tranquil")})
    monkeypatch.setattr(coding_jobs, "_loaded", {1: {"number": 1, "name": "Tic-Tac-Toe", "project": str(tmp_path / "Tic-Tac-Toe"), "copy": str(tmp_path / "gone"), "state": "brought in",
                                                    "task": "Add a score counter", "started": now - 400, "ended": now - 300}})
    monkeypatch.setattr(llm_engine, "_conversation_history", history)
    monkeypatch.setattr(llm_engine, "_last_reply_at", now)
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda *a: asked.append(a) or "CONFIRMATION REQUIRED: Shall I?")
    monkeypatch.setattr(llm_engine.memory_engine, "save_conversation_turn", lambda *a, **k: None)
    monkeypatch.setattr(llm_engine, "_auto_save_memory", lambda *a: None)
    monkeypatch.setattr(llm_engine.fact_learner, "learn_in_background", lambda *a: None)
    monkeypatch.setattr(llm_engine.care_engine, "notice", lambda *a: None)
    monkeypatch.setattr(llm_engine, "_build_chat_system_prompt", lambda *a: "")

    def brain(chat, task="Add a robot that plays well but not always the same."):
        def create(**kw):
            if not kw.get("stream"):
                return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=task))])
            return [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=chat[i:i + 5]))]) for i in range(0, len(chat), 5)]
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(shared, "get_brain", lambda smart=False: (client, "m"))
        monkeypatch.setattr(shared, "without_retries", lambda c: c)
        monkeypatch.setattr(llm_engine, "_who_answers", lambda prompt: (client, "m"))
        monkeypatch.setattr(llm_engine.brain_pool, "candidates", lambda c, m: [(client, "m")])
    return SimpleNamespace(history=history, asked=asked, brain=brain)


OFFER = [{"role": "user", "content": "I said add a robot to Tic-Tac-Toe."}, {"role": "assistant", "content": "I\u2019ll code it so it picks at random among the best. Shall I proceed?"}]


@pytest.mark.parametrize("said", ["Ya proceed.", "don't tell me anything, just do it. That's it.", "Can you complete it?", "yes"])
def test_yes_starts_the_job(talk, said):
    talk.history += OFFER
    talk.brain("")
    said_aloud = []
    assert llm_engine._generate_response_unlocked(said, said_aloud.append) == "Shall I?"
    assert talk.asked == [("start_coding_job", {"project": "Tic-Tac-Toe", "task": "Add a robot that plays well but not always the same."})]


@pytest.mark.parametrize("chat", [PAGE, "Very well, sir. I'll add a basic opponent to the game. Is that acceptable?", "[TOOLS]"])
def test_code_or_a_promise_becomes_the_job(talk, chat):
    talk.history += OFFER
    talk.brain(chat)
    aloud = []
    llm_engine._generate_response_unlocked("Keep it random but a strategic one, right?", aloud.append)
    assert talk.asked and talk.asked[0][0] == "start_coding_job"
    assert not any("<" in a or "I'll add" in a or "JavaScript" in a for a in aloud)


def test_yes_to_something_else_is_not_a_job(talk):
    talk.history += [{"role": "user", "content": "dentist on friday"}, {"role": "assistant", "content": "I can add it to your calendar, sir. Shall I?"}]
    assert not llm_engine._offered_to_build()


def test_said_twice_and_heard(talk, monkeypatch):
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_first_command", False)
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, False))
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: 0)
    assert directed_speech_engine._is_work_for_him("Add a robot to play when I am alone.")
    assert directed_speech_engine._is_work_for_him("I said add a robot to play when I am alone.")
    assert not directed_speech_engine._is_work_for_him("mummy has gone to the market with papa")


@pytest.mark.parametrize("said, tool, args", [
    ("Add a robot to play when I am alone.", "start_coding_job", {"project": "Tic-Tac-Toe", "task": "Add a robot to play when I am alone."}),
    ("I said add a robot to Tic-Tac-Toe.", "start_coding_job", {"project": "Tic-Tac-Toe", "task": "Add a robot to Tic-Tac-Toe."}),
    ("So in the tranquil cradle project, can you add my build by Mihir Mishraan project and send it to Claude?", "start_coding_job",
     {"project": "Tranquil", "task": "Add my build by Mihir Mishraan project"}),
    ("So what's going on in Intazam?", "project_news", {"project": "INTAZAAM"}),
    ("what changed in intazaam?", "project_news", {"project": "INTAZAAM"}),
    ("Can you show me the project you are working on now?", "show_project", {"project": "Tic-Tac-Toe"})])
def test_what_was_said_that_evening(talk, said, tool, args):
    assert coding_jobs.understand(said) == (tool, args)


@pytest.mark.parametrize("said", ["add milk to my shopping list", "make me a coffee now please", "write me a poem about rain", "change your voice to something else",
                                  "create a meeting with Areca tomorrow", "what's going on today", "fix the lights in my room please"])
def test_not_everything_is_about_the_project(talk, said):
    assert coding_jobs.understand(said) is None


def test_more_work_goes_to_the_open_job(talk, tmp_path):
    coding_jobs._loaded[1].update(state="done", copy=str(tmp_path))
    assert coding_jobs.understand("Add a robot to play when I am alone.") == ("continue_coding_job", {"message": "Add a robot to play when I am alone.", "job": 1})


# ── 22:02, the robot job is running ──

@pytest.fixture
def busy(talk):
    coding_jobs._loaded[2] = {**coding_jobs._loaded[1], "number": 2, "state": "running", "ended": None, "task": "Add a robot to Tic-Tac-Toe so I can play alone."}
    talk.history += [*OFFER, {"role": "user", "content": "Confirm."}, {"role": "assistant", "content": "Claude Code is working on it in Tic-Tac-Toe. I'll tell you when it's done."}]
    return talk


@pytest.mark.parametrize("said", ["So, okay.", "Okay, thank you.", "Alright then."])
def test_okay_is_not_a_second_request(busy, said):
    busy.brain("Very well, sir. I'll add the robot now.")
    assert llm_engine._generate_response_unlocked(said, None) == llm_engine._IN_HAND and not busy.asked


def test_nothing_new_is_not_a_second_request(busy):
    busy.brain(PAGE, task="NONE")
    assert llm_engine._generate_response_unlocked("so it will play against me", None) == llm_engine._IN_HAND and not busy.asked


def test_something_new_still_gets_through(busy, tmp_path):
    busy.brain(PAGE, task="Give the robot a name.")
    coding_jobs._loaded[2]["copy"] = str(tmp_path)
    llm_engine._generate_response_unlocked("and it needs a name as well, something funny", None)
    assert busy.asked == [("continue_coding_job", {"message": "Give the robot a name.", "job": 2})]


@pytest.mark.parametrize("said", ["So, once done, open it.", "open it when it's ready", "Alfred, as soon as it's finished show me the game"])
def test_open_it_once_done(busy, said):
    assert coding_jobs.understand(said) == ("show_when_done", {}) and directed_speech_engine._is_work_for_him(said)


@pytest.mark.parametrize("said", ["once dinner is ready I will show you", "call me when you are done"])
def test_other_things_when_done(busy, said):
    assert coding_jobs.understand(said) is None
