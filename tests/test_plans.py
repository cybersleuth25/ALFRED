"""24 December: "it should ask how was the test, what all happened... and even if I said I have something today, it should
ask should I add it to the calendar, and also remember it even if I didn't add it"."""
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import care_engine
import directed_speech_engine
import greeting_engine
import llm_engine
import persona_engine
import plans_engine as p
import proactive_engine as pe
import shared
import voice_engine
from tools import calendar_tools

NOW = datetime(2026, 12, 24, 15, 0)         # a Thursday


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(p, "enabled", lambda: True)
    monkeypatch.setattr(p, "_looked_at", 0.0)
    monkeypatch.setattr(p, "_offer_next", False)
    monkeypatch.setattr(llm_engine, "_conversation_history", [])
    monkeypatch.setattr(llm_engine, "_personal_at", 0.0)
    monkeypatch.setattr(llm_engine, "_last_reply_at", 0.0)
    monkeypatch.setattr(llm_engine, "_turn_source", "text")
    monkeypatch.setattr(calendar_tools, "add_event", lambda *a, **k: pytest.fail("touched the calendar"))
    monkeypatch.setattr(care_engine, "notice", lambda *a, **k: None)


@pytest.fixture
def calendar(monkeypatch):
    """A calendar that takes everything down."""
    added = []

    def add(title, start, minutes=60, all_day=False, remind=(), **k):
        added.append(SimpleNamespace(title=title, start=start, minutes=minutes, all_day=all_day, remind=list(remind)))
        return {"id": f"ev{len(added)}"}
    monkeypatch.setattr(calendar_tools, "add_event", add)
    return added


def one(text, now=NOW):
    found = p.read(text, now)
    assert len(found) == 1, found
    return found[0]


def say(text):
    """One turn, as far as the routes that need no model."""
    turn = llm_engine._Turn(text, time.time())
    return llm_engine._route_plan(turn)


# ── Understanding ──

@pytest.mark.parametrize("text, what, start, timed", [
    ("I have a DBMS test tomorrow at 10", "DBMS test", "2026-12-25 10:00", True),
    ("I've got my WT internals on Monday at 2 pm", "WT internals", "2026-12-28 14:00", True),
    ("Alfred, I have a WT test today at five", "WT test", "2026-12-24 17:00", True),
    ("my OS exam is on the 28th", "OS exam", "2026-12-28 09:00", False),
    ("My 5th semester exam is on Monday", "5th semester exam", "2026-12-28 09:00", False),
    ("We have a match this evening", "match", "2026-12-24 18:00", False),
    ("I'm meeting Rahul at 5", "meeting with Rahul", "2026-12-24 17:00", True),
    ("I have a date tonight", "date", "2026-12-24 20:00", False),
    ("kal mera exam hai", "exam", "2026-12-25 09:00", False),
    ("I have a meeting with Dr. Rao tomorrow at half past eleven", "meeting with Dr. Rao", "2026-12-25 11:30", True),
    ("Tomorrow\u2019s my interview at ten thirty", "interview", "2026-12-25 10:30", True),
    ("I'm going to Bangalore on Saturday", "trip to Bangalore", "2026-12-26 09:00", False),
    ("I have to submit the DBMS assignment by Friday", "submit the DBMS assignment", "2026-12-25 09:00", False),
    ("I have a dentist appointment on 3rd January at 11 am", "dentist appointment", "2027-01-03 11:00", True),
    ("my exams start from 4th January", "exams", "2027-01-04 09:00", False),
    ("so I have IA1 tomorrow at 9:30", "IA1", "2026-12-25 09:30", True),
    ("I have a meeting at 8", "meeting", "2026-12-24 20:00", True),
    ("in two hours I have a meeting", "meeting", "2026-12-24 17:00", True),
    ("I have a test tomorrow at 10, can you help me study?", "test", "2026-12-25 10:00", True),
])
def test_what_and_when(text, what, start, timed):
    plan = one(text)
    assert (plan["what"], plan["start"].strftime("%Y-%m-%d %H:%M"), plan["timed"]) == (what, start, timed)


@pytest.mark.parametrize("text", [
    "I have something today", "I have a headache today", "I had a test today", "if I have a test tomorrow", "I don't have a test tomorrow",
    "do I have a test tomorrow", "what's on tomorrow", "I have an idea for tomorrow", "I'm tired today", "I'm going to sleep at 10", "I have a unit test failing today",
    "I have college tomorrow", "I have a new laptop today", "I have been working since 10 today", "My birthday is on 15 March", "the test is tomorrow?", "how is the weather today",
    "even if I said that I have a test today, it should ask", "play believer", "I have ten minutes", "my test got cancelled today", ""])
def test_not_plans(text):
    assert p.read(text, NOW) == []


def test_two_at_once():
    assert [(x["what"], x["start"].day) for x in p.read("I have a DBMS test tomorrow and a viva on Monday", NOW)] == [("DBMS test", 25), ("viva", 28)]


@pytest.mark.parametrize("what, kind", [
    ("WT test", "exam"), ("CIE 2", "exam"), ("SEE", "exam"), ("exam results", "results"), ("doctor's appointment", "doctor"), ("Go to Omar", "to do"), ("Call with Rahul", "meeting"),
    ("call", "meeting"), ("Design review", "meeting"), ("project presentation", "show"), ("Movie with friends", "party"), ("Diwali", "other"), ("study group", "other")])
def test_kinds(what, kind):
    assert p.kind_of(what) == kind


# ── "Shall I put it in your calendar?" ──

def test_he_offers_and_yes_puts_it_in_with_a_reminder(calendar):
    said = say("I have a DBMS test tomorrow at 10")
    assert "DBMS test tomorrow at 10 in the morning" in said and "calendar" in said and said.endswith("?")
    assert not calendar                                 # not before they say so
    done = say("yes please")
    assert calendar[0].title == "DBMS test" and calendar[0].start.hour == 10 and calendar[0].remind == [60] and not calendar[0].all_day
    assert "Done" in done and "an hour before" in done
    assert say("yes") is None                           # said once, done once
    assert len(calendar) == 1


def test_no_and_he_remembers_all_the_same():
    say("I have a DBMS test tomorrow at 10")
    assert "remember" in (said := say("no, it's fine")) or "mind" in said or "got it" in said
    tomorrow = datetime.now() + timedelta(days=1)
    midnight = tomorrow.replace(hour=0, minute=0)
    assert "DBMS test" in p.also_between(midnight, midnight.replace(hour=23, minute=59))
    assert "DBMS test" in p.for_prompt()
    assert "you told me: DBMS test" in calendar_tools.get_calendar_events("tomorrow")       # even with no calendar at all


@pytest.mark.parametrize("reply, hour, all_day", [("yes, it's at 11", 11, False), ("2 pm", 14, False), ("ten thirty", 10, False), ("yes", None, True)])
def test_the_time_can_come_later(calendar, reply, hour, all_day):
    assert "time" in say("I have a viva tomorrow")
    say(reply)
    assert calendar[0].all_day is all_day and (all_day or calendar[0].start.hour == hour)


def test_a_reminder_when_they_want_it(calendar):
    say("I have an interview tomorrow at 10")
    assert "30 minutes before" in say("yes, remind me 30 minutes before")
    assert calendar[0].remind == [30]


def test_corrected_first(calendar):
    say("I have a viva tomorrow at 10")
    assert "11" in (said := say("no, it's at 11")) and said.endswith("?") and not calendar
    say("yes")
    assert calendar[0].start.hour == 11


def test_added_at_once_when_asked_in_the_same_breath(calendar):
    assert "Done" in say("I have a viva tomorrow at 10, add it to my calendar")
    assert calendar[0].title == "Viva"


@pytest.mark.parametrize("reply", ["play believer", "what's the time", "yes play something", "I'm so bored of this", "not today"])
def test_something_else_is_not_an_answer(calendar, reply):
    say("I have a viva tomorrow at 10")
    say(reply)
    assert not calendar and not p.pending_offer()


def test_a_request_comes_first_and_he_still_remembers():
    assert say("I have a test tomorrow, so play something calm") is None
    assert [x["what"] for x in p.coming()] == ["test"]


def test_nervous_first_then_the_calendar(monkeypatch):
    spoken = []

    def chat(turn):
        assert "do NOT end with a question" in p.for_prompt()
        llm_engine._conversation_history.append({"role": "assistant", "content": "You know more than you think, sir."})
        return "You know more than you think, sir."
    monkeypatch.setattr(llm_engine, "_chat_path", chat)
    turn = llm_engine._Turn("I'm so nervous, I have a viva tomorrow", time.time(), spoken.append)
    said = llm_engine._route_plan(turn)
    assert said.startswith("You know more") and "calendar" in said and "calendar" in spoken[0]
    assert "do NOT end" not in p.for_prompt() and p.pending_offer(llm_engine._last_said())


def test_no_calendar_just_now_then_later(monkeypatch, calendar):
    working = calendar_tools.add_event
    monkeypatch.setattr(calendar_tools, "add_event", lambda *a, **k: (_ for _ in ()).throw(ConnectionError(calendar_tools.why_not())))
    say("I have a DBMS test tomorrow at 10")
    said = say("yes")
    assert "note" in said and "sign in to my calendar" in said and "Done" not in said
    monkeypatch.setattr(calendar_tools, "add_event", working)
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: None)
    p.look(force=True)
    assert calendar[0].title == "DBMS test"


def test_moved_and_cancelled():
    p.remember(one("I have a DBMS test tomorrow at 10"), NOW)
    p.remember(one("I have a WT test on Monday"), NOW)
    p.remember(one("my DBMS test got moved to Tuesday"), NOW)
    assert {x["what"]: x["start"].day for x in p.coming(NOW, 200)} == {"DBMS test": 29, "WT test": 28}
    p.overhear("the WT test is cancelled", NOW)
    assert [x["what"] for x in p.coming(NOW, 200)] == ["DBMS test"]


def test_two_meetings_are_two_meetings():
    p.remember(one("I have a meeting tomorrow at 5"), NOW)
    p.remember(one("I have a meeting on Monday at 5"), NOW)
    assert len(p.coming(NOW, 200)) == 2


# ── What is in the calendar ──

def _event(summary, start, hours=1.0, eid=None, **more):
    start = start.astimezone()
    return {"id": eid or summary, "summary": summary, "start": start, "end": start + timedelta(hours=hours), "all_day": False, "location": "", "meet": False,
            "recurring": False, "birthday": False, **more}


def test_he_asks_about_what_was_in_the_calendar(monkeypatch):
    events = [_event("WT test", NOW.replace(hour=9)), _event("Standup call", NOW.replace(hour=11)), _event("DS class", NOW.replace(hour=12), recurring=True),
              _event("Zain Birthday", NOW.replace(hour=0), all_day=True, birthday=True)]
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: events)
    p.look(NOW, force=True)
    p.look(NOW, force=True)                             # twice is still one of each
    assert sorted(x["what"] for x in p._rows()) == ["Standup call", "WT test", "Zain Birthday"]
    q = p.question("sir", NOW)
    assert "WT test" in q["line"] and q["line"].endswith("?") or "everything" in q["line"] or "all about it" in q["line"]
    assert p.question("sir", NOW)["line"] == q["line"]  # the words he has chosen, and rendered, are the ones he says
    p.asked(q, NOW)
    assert p.question("sir", NOW) is None               # once; and a call isn't worth speaking up about


def test_not_before_it_is_over_nor_days_later(monkeypatch):
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: [_event("WT test", NOW.replace(hour=14), hours=2)])
    p.look(NOW, force=True)
    assert p.question("sir", NOW) is None
    assert p.question("sir", NOW.replace(hour=16, minute=20))
    assert "yesterday" in p.question("sir", NOW + timedelta(days=1, hours=-6))["line"] or p._ready
    assert p.question("sir", NOW + timedelta(days=4)) is None


def test_taken_out_of_the_calendar_it_is_forgotten_but_not_what_they_told_him(monkeypatch):
    p.remember(one("I have a viva tomorrow at 10"), NOW)
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: [_event("OS exam", NOW + timedelta(days=1)), _event("Viva", NOW.replace(day=25, hour=10))])
    p.look(NOW, force=True)
    assert len(p._rows()) == 2                          # the viva they told him about and the one in the calendar are one
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: None)
    p.look(NOW, force=True)
    assert len(p._rows()) == 2                          # couldn't look: nothing is forgotten
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: [_event("Viva", NOW.replace(day=25, hour=10))])
    p.look(NOW, force=True)
    assert [x["what"] for x in p._rows()] == ["viva"]


@pytest.mark.parametrize("what, kind, contains", [
    ("Go to Omar", "to do", "go to Omar"), ("Dentist", "doctor", "visit to the dentist"), ("Rahul's wedding", "party", "was Rahul's wedding"), ("date", "date", "your date"), ("submit my report", "to do", "your report")])
def test_said_as_people_say_it(what, kind, contains):
    plan = {"what": what, "kind": kind, "start": NOW, "timed": True}
    lines = {p._question(plan, "sir", NOW) for _ in range(40)}
    assert all("the Rahul" not in x and "{" not in x and " my " not in x for x in lines)
    assert any(contains in x for x in lines)


# ── Asking, and hearing the answer ──

def _over(what="DBMS test"):
    now = datetime.now()
    return p._run("INSERT INTO plans (what, kind, starts, ends, timed, part, source, created_at) VALUES (?, ?, ?, ?, 1, '', 'told', ?)",
                  (what, p.kind_of(what), (now - timedelta(hours=3)).strftime(p._FMT), (now - timedelta(hours=1)).strftime(p._FMT), now.isoformat()))


def test_the_answer_is_talked_about_and_kept(monkeypatch):
    _over()
    q = p.question("sir")
    p.asked(q)
    llm_engine.note_spoken(q["line"])
    seen = []
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: seen.append(p.for_prompt()) or "Normalisation, sir? The cruelty.")
    assert say("It went okay, I messed up normalization") == "Normalisation, sir? The cruelty."
    assert "YOU HAVE JUST ASKED" in seen[0] and "DBMS test" in seen[0]
    assert llm_engine._who_answers("it was long")[1]    # and the warm model carries on
    assert p._rows("outcome IS NOT NULL")[0]["outcome"] == "It went okay, I messed up normalization"
    monkeypatch.setattr(p, "_asked", None)
    assert "messed up normalization" in p.for_prompt()  # next week he still knows


@pytest.mark.parametrize("command", ["play believer", "what's the weather", "take a screenshot", "brief me"])
def test_a_command_is_not_an_answer(monkeypatch, command):
    _over()
    q = p.question("sir")
    p.asked(q)
    llm_engine.note_spoken(q["line"])
    monkeypatch.setattr(llm_engine, "_chat_path", lambda turn: pytest.fail("chatted about it"))
    assert say(command) is None
    assert not p._rows("outcome IS NOT NULL")


def test_told_before_he_could_ask():
    _over()
    p.overhear("the WT test went well")                 # another one
    assert p.question("sir")
    p.overhear("the test went well")
    assert p.question("sir") is None or "day" in p.question("sir")["about"]


def test_a_long_answer_is_meant_for_him(monkeypatch):
    monkeypatch.setattr(shared, "alfred_awake", True)
    monkeypatch.setattr(shared, "awaiting_first_command", False)
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, []))
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda t: False)
    monkeypatch.setattr(voice_engine, "get_last_spoken_time", lambda: time.time() - 12)
    long = "pretty well but the third question was all about normalization and the paper was far too long for everybody"
    assert not directed_speech_engine.is_speech_directed(long)[0]
    p.asked({"ids": [], "line": "How did it go, sir?", "about": "the test"})
    assert directed_speech_engine.is_speech_directed(long)[0]


def test_how_was_your_day_once_an_evening():
    evening = NOW.replace(hour=20)
    assert p.question("sir", NOW) is None
    q = p.question("sir", evening)
    assert q["about"] == "their day" and "sir" in q["line"]
    p.asked(q, evening)
    assert p.question("sir", evening + timedelta(hours=1)) is None
    assert p.question("sir", evening + timedelta(days=1))
    assert p.question("sir", evening.replace(hour=23, minute=30) + timedelta(days=1)) is None


def test_the_small_things_come_up_with_the_day(monkeypatch):
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: [_event("Meeting with Rahul", NOW.replace(hour=16))])
    p.look(NOW, force=True)
    assert p.question("sir", NOW.replace(hour=18)) is None
    assert "your meeting with Rahul at 4" in p.question("sir", NOW.replace(hour=20))["line"]


def test_off_means_off(monkeypatch):
    _over()
    monkeypatch.setenv("ALFRED_ASKS_AFTER", "false")
    assert p.question("sir") is None
    monkeypatch.delenv("ALFRED_ASKS_AFTER")
    monkeypatch.setattr(p, "enabled", lambda: False)
    assert p.question("sir") is None and say("I have a viva tomorrow at 10") is None


# ── By himself ──

@pytest.fixture
def at_the_desk(monkeypatch):
    monkeypatch.setattr(pe, "_busy", lambda: False)
    monkeypatch.setattr(pe, "_owner_present", lambda: True)
    monkeypatch.setattr(pe, "_last_normal_at", 0.0)
    monkeypatch.setattr(greeting_engine, "gone_a_while", lambda: True)
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, []))
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: SimpleNamespace(name="alfred", honorific="sir", display_name="Alfred"))
    monkeypatch.setattr(calendar_tools, "events_between", lambda *a: [])
    monkeypatch.setenv("ALFRED_QUIET_HOURS", "0-0")
    for flag in ("alfred_halted", "omega_active", "alfred_awake", "focus_mode_active", "force_wake"):
        monkeypatch.setattr(shared, flag, False, raising=False)
    monkeypatch.setattr(shared, "context_current_activity", "coding")


def test_he_brings_it_up_himself_and_wakes_to_listen(at_the_desk):
    _over()
    pe._ask_after(datetime.now())
    assert shared.force_wake
    assert "DBMS test" in p.take_question()["line"]
    assert p.take_question() is None


@pytest.mark.parametrize("why, value", [("alfred_halted", True), ("omega_active", True), ("alfred_awake", True), ("context_current_activity", "communication"), ("context_current_activity", "entertainment")])
def test_but_never_at_a_bad_moment(at_the_desk, monkeypatch, why, value):
    _over()
    monkeypatch.setattr(shared, why, value)
    pe._ask_after(datetime.now())
    assert not shared.force_wake


def test_nor_in_front_of_other_people(at_the_desk, monkeypatch):
    _over("date")
    monkeypatch.setattr(directed_speech_engine, "presence", lambda: (True, ["Priya"]))
    pe._ask_after(datetime.now())
    assert not shared.force_wake


def test_care_leaves_a_test_to_the_plans(monkeypatch):
    monkeypatch.undo()
    started = []
    monkeypatch.setattr("fact_learner.enabled", lambda: True)
    monkeypatch.setattr(care_engine.threading, "Thread", lambda **k: started.append(k["args"]) or SimpleNamespace(start=lambda: None))
    care_engine.notice("I have a DBMS test tomorrow at 10")
    assert not started
    care_engine.notice("I have a terrible headache")
    care_engine.notice("I'm so nervous, I have a viva tomorrow")
    assert [a[0] for a in started] == ["I have a terrible headache", "I'm so nervous, I have a viva tomorrow"] and started[1][2]


@pytest.mark.parametrize("prompt, title", [("add event DBMS test tomorrow at 10", "DBMS test"), ("schedule a meeting with Rahul tomorrow at 4 pm", "Meeting with Rahul"), ("Schedule dentist appointment on Monday", "Dentist appointment")])
def test_titles_as_they_said_them(monkeypatch, prompt, title):
    calls = []
    monkeypatch.setattr(llm_engine.core_tools, "execute_tool", lambda name, args: calls.append(args) or "ok")
    llm_engine._reply_schedule_event(llm_engine._Turn(prompt, time.time()), True)
    assert calls[0]["title"] == title
