"""Telegram card formatting/throttling and the morning/evening digest helpers."""
import asyncio

import pytest

import briefing_engine
import debrief_engine
import digest_store
import telegram_notifier as tn


@pytest.fixture(autouse=True)
def _tmp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(digest_store, "DB_PATH", str(tmp_path / "digests.sqlite"))


GOOD_JUDGE = '{"score": 9, "feedback": "ok"}'


# ── card formatting ──

def test_format_message_structure_and_escaping():
    msg = tn.format_message("Disk <full>", "body & more", severity="critical",
                            category="System", fields={"Drive": "C:", "Empty": ""})
    assert msg.startswith("🚨 <b>Disk &lt;full&gt;</b>")
    assert "<i>System · CRITICAL</i>" in msg
    assert "body &amp; more" in msg
    assert "▫️ <b>Drive:</b> C:" in msg
    assert "Empty" not in msg          # blank fields are dropped
    assert "🕒" in msg


def test_parse_legacy_label_and_emoji():
    title, body, sev, cat, fields = tn._parse_legacy(
        "⚠️ BATTERY LOW: 12% — NOT charging. Plug in your charger, sir.")
    assert title == "Battery Low" and sev == "warning"
    assert "12%" in body


def test_parse_legacy_tag_becomes_title_with_fields():
    title, body, sev, cat, fields = tn._parse_legacy(
        "[Deep Research Swarm Complete]\nTopic: AI\nSaved to: a.md")
    assert title == "Deep Research Swarm Complete" and sev == "success"
    assert fields == {"Topic": "AI", "Saved to": "a.md"}


def test_parse_legacy_focus_mode_and_critical_words():
    title, body, sev, cat, _ = tn._parse_legacy("⚠️ Focus Mode: Absence detected! Where did you go?")
    assert cat == "Focus Mode" and title == "Absence detected!" and body == "Where did you go?"
    assert tn._parse_legacy("Intruder at the door")[2] == "critical"


# ── sending: splitting, plain-text fallback, throttling ──

class _Bot:
    def __init__(self, fail_html=False):
        self.sent, self.fail_html = [], fail_html

    async def send_message(self, chat_id, text, **kw):
        if self.fail_html and kw.get("parse_mode") == "HTML":
            raise Exception("Bad Request: can't parse entities")
        self.sent.append((text, kw))

    async def send_photo(self, chat_id, photo, caption, **kw):
        self.sent.append((caption, kw))


def _wire(monkeypatch, bot):
    monkeypatch.setattr(tn, "_get_bot", lambda: bot)
    monkeypatch.setattr(tn, "TELEGRAM_CHAT_ID", "1")
    tn._last_sent.clear()


def test_long_message_is_split_under_limit(monkeypatch):
    bot = _Bot()
    _wire(monkeypatch, bot)
    text = "\n".join("x" * 100 for _ in range(120))      # ~12k chars
    assert asyncio.run(tn._send_message_async(text)) is True
    assert len(bot.sent) >= 3 and all(len(t) <= 4096 for t, _ in bot.sent)


def test_parse_error_falls_back_to_plain_text(monkeypatch):
    bot = _Bot(fail_html=True)
    _wire(monkeypatch, bot)
    assert asyncio.run(tn._send_message_async("<b>hi</b>")) is True
    assert bot.sent == [("hi", {})]


def test_repeat_alerts_are_suppressed_then_counted(monkeypatch):
    bot = _Bot()
    _wire(monkeypatch, bot)
    assert tn.notify("Absence", "a", severity="warning", category="Focus") is True
    assert tn.notify("Absence", "b", severity="warning", category="Focus") is False
    assert tn.notify("Absence", "c", severity="warning", category="Focus") is False
    assert tn.notify("Other", "x", category="Focus") is True      # different title not throttled
    assert len(bot.sent) == 2
    # cooldown elapsed -> next one reports what was suppressed
    tn._last_sent[("Focus", "Absence", None)][0] -= 3600
    assert tn.notify("Absence", "d", severity="warning", category="Focus") is True
    assert "2 similar alert(s)" in bot.sent[-1][0]


def test_dedupe_can_be_bypassed(monkeypatch):
    bot = _Bot()
    _wire(monkeypatch, bot)
    assert tn.notify("Same", dedupe=False) and tn.notify("Same", dedupe=False)
    assert len(bot.sent) == 2


# ── briefing digest ──

def test_sections_ordered_and_empty_sources_omitted():
    secs = briefing_engine._collect_sections(
        "morning", {"temp_c": 24, "description": "Light Rain", "rain_chance": 70}, "", 0,
        "Two meetings.", "Battery at 20 percent.", "")
    assert [n for n, _ in secs] == ["ALERTS", "CALENDAR", "WEATHER"]
    assert "High chance of rain" in secs[-1][1]
    assert briefing_engine._collect_sections("morning", {}, "", 0, "", "", "") == []


def test_clean_for_speech_strips_markup():
    out = briefing_engine._clean_for_speech("## Hi\n- **Good** morning 😀 sir\n- tasks")
    assert out == "Hi Good morning sir tasks"


def test_digest_checks_flag_length_and_honorific():
    assert briefing_engine._digest_problem("", "sir")
    assert briefing_engine._digest_problem("word " * 201, "sir")
    assert "sir" in briefing_engine._digest_problem("sir sir sir sir", "sir")
    assert briefing_engine._digest_problem("Good morning, sir. All clear.", "sir") is None


def test_digest_checks_flag_invented_figures_and_count_whole_words():
    data = "Today is Tuesday, 10 November 2026, 07:05.\n[WEATHER] 24 degrees Celsius, clear."
    assert briefing_engine._digest_problem("Good morning, sir. It is 24 degrees at 7:05.", "sir", data) is None
    assert "31" in briefing_engine._digest_problem("Good morning, sir. It is 31 degrees.", "sir", data)
    # "sir" inside other words is not the honorific
    assert briefing_engine._digest_problem("Sir, the sirens you desire stir a siren.", "sir") is None


def test_sound_first_draft_survives_a_rule_breaking_rewrite(monkeypatch):
    calls = _fake_llm(monkeypatch, ["Draft one, sir.", "word " * 250],
                      judge='{"score": 5, "feedback": "too terse"}')
    assert _compose() == "Draft one, sir."
    assert len(calls) == 2
    assert digest_store.latest("morning").score == 5.0


def test_fallback_digest_keeps_order():
    secs = [("ALERTS", "Low battery."), ("WORLD", "Markets rally")]
    out = briefing_engine._fallback_digest("sir", "morning", secs)
    assert out == "Good morning, sir. Low battery. Markets rally."


def test_debrief_sections_and_fallback():
    tasks = {"completed": ["a"], "pending": [{"task": "b", "deadline": None}]}
    secs = debrief_engine._debrief_sections(tasks, [{"x": 1}], 30, 240, 2, 1, "80%", [])
    assert [n for n, _ in secs][:3] == ["SECURITY", "TASKS", "FOCUS"]
    assert "13 percent" in secs[2][1] or "12 percent" in secs[2][1]
    out = debrief_engine._fallback_debrief("sir", "today", [("A", "Hi")])
    assert out == "Good evening, sir. Hi. Rest well."


# ── end-to-end LLM path (fake model) ──

class _FakePersona:
    personality_prompt = "You are Alfred."
    honorific = "sir"
    display_name = "Alfred"

    def get_title(self, name):
        return "sir"


def _fake_llm(monkeypatch, replies, judge=GOOD_JUDGE):
    """replies: successive drafts. Judge calls (recognised by their system prompt) get `judge`."""
    import llm_engine
    import persona_engine
    calls = []

    def chat(messages, options=None):
        if "strict quality judge" in messages[0]["content"]:
            return {"model": "fake-model", "message": {"content": judge}}
        calls.append(messages)
        r = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(r, Exception):
            raise r
        return {"model": "fake-model", "message": {"content": r}}

    monkeypatch.setattr(llm_engine, "chat", chat)
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: _FakePersona())
    return calls


def _compose():
    return briefing_engine._compose_digest(
        user_name="x", time_context="morning", weather={"temp_c": 20, "description": "Clear"},
        cached_note="", task_count=0, calendar_summary="One meeting.", batt_warning="", headline="")


def test_digest_accepts_clean_llm_output_and_strips_markup(monkeypatch):
    calls = _fake_llm(monkeypatch, ["**Good morning, sir.** One meeting today."])
    assert _compose() == "Good morning, sir. One meeting today."
    assert len(calls) == 1
    sysmsg = calls[0][0]["content"]
    assert "Zero hallucination" in sysmsg and "No markdown" in sysmsg
    assert "[CALENDAR] One meeting." in calls[0][1]["content"]


def test_digest_regenerates_once_then_accepts(monkeypatch):
    calls = _fake_llm(monkeypatch, ["word " * 250, "Good morning, sir. One meeting."])
    assert _compose() == "Good morning, sir. One meeting."
    assert len(calls) == 2 and "Rewrite it" in calls[1][-1]["content"]


def test_digest_falls_back_after_two_bad_outputs(monkeypatch):
    calls = _fake_llm(monkeypatch, ["word " * 250])
    out = _compose()
    assert len(calls) == 2
    assert out.startswith("Good morning, sir.") and "One meeting." in out


def test_digest_falls_back_when_llm_raises(monkeypatch):
    _fake_llm(monkeypatch, [RuntimeError("down")])
    assert "One meeting." in _compose()


def _fake_synth(drafts, judge=GOOD_JUDGE):
    it = iter(drafts)

    def synth(messages):
        if "strict quality judge" in messages[0]["content"]:
            return judge
        return next(it)
    return synth


def test_debrief_synthesis_retries_and_falls_back(monkeypatch):
    monkeypatch.setattr(debrief_engine, "_synthesize", _fake_synth(["word " * 250, "Good evening, sir. Rest well."]))
    monkeypatch.setattr(debrief_engine.voice_engine, "speak", lambda *_: None)
    monkeypatch.setattr(debrief_engine, "DEBRIEF_DIR", __import__("tempfile").mkdtemp())
    res = debrief_engine.generate_executive_debrief(speak=False)
    assert res["spoken_text"] == "Good evening, sir. Rest well."
    monkeypatch.setattr(debrief_engine, "_synthesize", _fake_synth(["", ""]))
    res = debrief_engine.generate_executive_debrief(speak=False)
    assert res["spoken_text"].startswith("Good evening,") and res["spoken_text"].endswith("Rest well.")
    assert [d.kind for d in digest_store.history()] == ["evening", "evening"]


# ── scheduled-job tracking ──

def test_tracked_job_records_success_and_failure(monkeypatch):
    import cron_engine
    monkeypatch.setattr(cron_engine, "_telegram_available", False)
    monkeypatch.setattr(cron_engine.shared, "push_log", lambda *a, **k: logs.append(a))
    logs = []
    cron_engine.JOB_STATUS.clear()

    @cron_engine._tracked("demo")
    def ok():
        return 5

    @cron_engine._tracked("boom")
    def bad():
        raise ValueError("nope")

    assert ok() == 5 and bad() is None            # failure must not propagate
    st = cron_engine.get_job_status()
    assert st["demo"]["ok"] is True and st["demo"]["failures"] == 0
    assert st["boom"]["ok"] is False and "ValueError: nope" in st["boom"]["error"]
    assert any("boom" in a[0] for a in logs)      # visible in the UI log


def test_distinct_incidents_are_not_throttled_together(monkeypatch):
    bot = _Bot()
    _wire(monkeypatch, bot)
    assert tn.notify("USB Insertion", severity="critical", category="Security", fields={"Incident": "#1"})
    assert tn.notify("USB Insertion", severity="critical", category="Security", fields={"Incident": "#2"})
    assert not tn.notify("USB Insertion", severity="critical", category="Security", fields={"Incident": "#2"})


def test_jobs_endpoint_hides_error_messages(monkeypatch):
    import cron_engine
    from fastapi.testclient import TestClient
    from web.app import app
    cron_engine.JOB_STATUS.clear()
    cron_engine.JOB_STATUS["x"] = {"runs": 1, "failures": 1, "ok": False,
                                   "error": "HTTPError: https://api.example/?key=SECRET"}
    body = TestClient(app).get("/api/jobs").json()
    assert body["x"]["error"] == "HTTPError" and "SECRET" not in str(body)
    assert cron_engine.JOB_STATUS["x"]["error"].startswith("HTTPError: https")  # full text kept locally


# ── digest store + scoring ──

def test_store_roundtrip_and_delivery_channels():
    art = digest_store.DigestArtifact(kind="morning", text="Hello", sources=["WEATHER"], model="m", score=8.5)
    digest_store.save(art)
    digest_store.mark_delivered(art.id, "voice")
    digest_store.mark_delivered(art.id, "telegram")
    digest_store.mark_delivered(art.id, "voice")        # idempotent
    got = digest_store.latest("morning")
    assert got.text == "Hello" and got.score == 8.5 and got.channels == ["voice", "telegram"]
    assert digest_store.latest("evening") is None


def test_parse_verdict_tolerates_fences_and_garbage():
    fenced = '```json\n{"score": 6.5, "feedback": "too long"}\n```'
    assert digest_store.parse_verdict(fenced) == (6.5, "too long")
    assert digest_store.parse_verdict('{"score": 99}')[0] == 10.0
    assert digest_store.parse_verdict("score: 7")[0] == 7.0
    assert digest_store.parse_verdict("no idea") == (None, "")


def test_evaluator_failure_is_ignored():
    def boom(_):
        raise RuntimeError("judge down")
    assert digest_store.evaluate("t", "c", boom) == (None, "")


def test_low_score_triggers_one_rewrite_with_feedback(monkeypatch):
    calls = _fake_llm(monkeypatch, ["Draft one, sir.", "Draft two, sir."],
                      judge='{"score": 4, "feedback": "invented a fact"}')
    out = _compose()
    assert len(calls) == 2
    assert "quality score 4.0/10: invented a fact" in calls[1][-1]["content"]
    assert out == "Draft two, sir."                      # rule-clean second draft is delivered
    art = digest_store.latest("morning")
    assert art.regenerated is True and art.score == 4.0 and art.model == "fake-model"
    assert art.sources == ["CALENDAR", "WEATHER"]


def test_good_score_is_stored_without_rewrite(monkeypatch):
    calls = _fake_llm(monkeypatch, ["Good morning, sir. One meeting."])
    _compose()
    art = digest_store.latest("morning")
    assert len(calls) == 1 and art.score == 9.0 and art.regenerated is False


def test_fallback_is_stored_with_no_score(monkeypatch):
    _fake_llm(monkeypatch, [RuntimeError("down")])
    _compose()
    art = digest_store.latest("morning")
    assert art.score is None and art.feedback == "deterministic fallback"


# ── briefing sources: headline cleanup, weather fallback, yesterday recap ──

def test_headline_cleanup():
    c = briefing_engine._clean_headline
    assert c("The 2026 U.S. midterm elections have concluded; live updates and maps - Euronews.com") == \
        "The 2026 U.S. midterm elections have concluded"
    assert c("Markets rally as RBI holds rates steady - The Hindu") == "Markets rally as RBI holds rates steady"
    assert c("US Midterms 2026 Live Updates: Voting continues across the country") == \
        "US Midterms 2026: Voting continues across the country"
    assert c("Watch: video") == "" and c("Sponsored: buy shoes now at the best price today") == ""


def test_weather_falls_back_to_open_meteo(monkeypatch):
    monkeypatch.setattr(briefing_engine, "_get_weather_wttr", lambda: {})
    monkeypatch.setattr(briefing_engine, "_get_weather_open_meteo", lambda: {"temp_c": 20})
    assert briefing_engine._get_weather_data() == {"temp_c": 20}
    monkeypatch.setattr(briefing_engine, "_get_weather_wttr", lambda: {"temp_c": 30})
    assert briefing_engine._get_weather_data() == {"temp_c": 30}


def test_open_meteo_parsing(monkeypatch):
    class R:
        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    def fake_get(url, params=None, timeout=None):
        if "geocoding" in url:
            return R({"results": [{"latitude": 13.3, "longitude": 75.7}]})
        return R({"current": {"temperature_2m": 20.4, "apparent_temperature": 22.6,
                              "relative_humidity_2m": 90, "weather_code": 63, "wind_speed_10m": 3},
                  "hourly": {"precipitation_probability": [55] * 24}})

    monkeypatch.setattr(briefing_engine.requests, "get", fake_get)
    w = briefing_engine._get_weather_open_meteo()
    assert w["temp_c"] == 20 and w["description"] == "Rain" and w["rain_chance"] == 55


def test_yesterday_recap_from_saved_stats():
    import datetime
    y = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    assert briefing_engine._yesterday_line() == ""
    digest_store.save_daily_stats(y, {"focus_minutes": 90, "tasks_completed": 2, "streak": 4})
    line = briefing_engine._yesterday_line()
    assert line == "Yesterday: 90 focus minutes, 2 tasks completed, a 4 day study streak."
    secs = briefing_engine._collect_sections("morning", {}, "", 0, "", "", "", yesterday=line)
    assert secs == [("YESTERDAY", line)]


def test_debrief_saves_daily_stats(monkeypatch, tmp_path):
    import datetime
    monkeypatch.setattr(debrief_engine, "_synthesize", _fake_synth(["Good evening, sir. Rest well."]))
    monkeypatch.setattr(debrief_engine, "DEBRIEF_DIR", str(tmp_path))
    debrief_engine.generate_executive_debrief(speak=False)
    assert "focus_minutes" in digest_store.get_daily_stats(datetime.date.today().isoformat())


# ── speech pause button (backend half) ──

def test_stop_clears_paused_state(monkeypatch):
    import asyncio
    import shared
    import voice_engine
    from web import app as webapp
    monkeypatch.setattr(voice_engine, "stop_speaking", lambda: None)
    shared.push_pause_state(True)
    asyncio.run(webapp.api_speech_stop())
    assert shared.speech_paused is False
    events = []
    while not shared.event_queue.empty():
        events.append(shared.event_queue.get_nowait())
    assert {"type": "pause", "value": False} in events
    shared.alfred_halted = False


def test_pause_endpoint_reports_state(monkeypatch):
    import asyncio
    import voice_engine
    from web import app as webapp
    monkeypatch.setattr(voice_engine, "toggle_pause", lambda: True)
    monkeypatch.setattr(voice_engine, "is_speaking", lambda: True)
    body = asyncio.run(webapp.api_speech_pause()).body
    assert b'"paused":true' in body and b'"speaking":true' in body


# ── voice "pause" / "resume" while Alfred talks ──

def test_pause_resume_intent():
    import barge_in_engine as b
    assert b.pause_resume_intent("pause", paused=False) == "pause"
    assert b.pause_resume_intent("alfred pause please", paused=False) == "pause"
    assert b.pause_resume_intent("resume", paused=True) == "resume"
    assert b.pause_resume_intent("carry on", paused=True) == "resume"
    assert b.pause_resume_intent("resume", paused=False) is None      # nothing paused: not ours
    assert b.pause_resume_intent("pause", paused=True) is None
    assert b.pause_resume_intent("he paused briefly", paused=False) is None
    assert "pause" not in b.INTERRUPT_KEYWORDS                          # pausing must not cut speech off


def test_barge_in_worker_pauses_then_resumes_without_stopping(monkeypatch):
    import sys
    import types
    import barge_in_engine as b
    import aec_engine
    import voice_engine

    state = {"paused": False, "stopped": 0, "events": []}
    monkeypatch.setattr(b, "_look", lambda pcm: "pause")        # what the silent check hears over him
    script = iter(["", "pause", "", "", "resume", "", ""])

    class Stream:
        closed = False

        def get_read_available(self):
            return 0

        def read(self, n, exception_on_overflow=False):
            return b"\x10\x00" * n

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
            import json
            try:
                return json.dumps({"partial": next(script)})
            except StopIteration:
                _stop.set()
                return json.dumps({"partial": ""})

    class Gate:
        floor, margin = 0.0, 1.0

        def feed(self, _):
            pass

        def voice_present(self):
            return True

    _stop = b._stop_monitoring_flag
    _stop.clear()
    monkeypatch.setattr(b, "_open_mic", lambda: (Stream(), None))
    monkeypatch.setattr(b, "_get_vosk_model", lambda: object())
    monkeypatch.setitem(sys.modules, "vosk", types.SimpleNamespace(KaldiRecognizer=Rec))
    monkeypatch.setattr(aec_engine, "InterruptGate", Gate)
    monkeypatch.setattr(aec_engine, "is_cancelling", lambda: True)
    monkeypatch.setattr(voice_engine, "is_speaking", lambda: True)
    monkeypatch.setattr(voice_engine, "is_self_echo", lambda t: False)
    monkeypatch.setattr(voice_engine, "is_paused", lambda: state["paused"])

    def pause():
        state["paused"] = True
        state["events"].append("pause")

    def resume():
        state["paused"] = False
        state["events"].append("resume")

    monkeypatch.setattr(voice_engine, "pause_speaking", pause)
    monkeypatch.setattr(voice_engine, "resume_speaking", resume)
    monkeypatch.setattr(voice_engine, "stop_speaking", lambda: state.__setitem__("stopped", state["stopped"] + 1))
    b._barge_in_worker()
    assert state["events"] == ["pause", "resume"]
    assert state["stopped"] == 0                        # loud audio while paused must not cut the sentence


# ── Devanagari commands, movement talk, mail section, notch ──

def test_romanize_commands():
    import llm_engine as le
    assert le._romanize_commands("गाना बजाओ") == "gaana bajao"
    assert le._romanize_commands("गाना बंद करो") == "gaana band karo"
    assert le._romanize_commands("कल का शेड्यूल बताओ") == "kal ka schedule batao"
    assert le._romanize_commands("play believer") == "play believer"           # Latin text untouched
    assert le._romanize_commands("नमस्ते दोस्त") == "नमस्ते दोस्त"                  # unknown words stay as written


def test_movement_talk_is_ignored_but_commands_still_route():
    import llm_engine as le

    class T:
        def __init__(self, s):
            self.lower = s

    for ok in ("go back home", "let's head to bed", "i need to go to work", "come back to the room"):
        assert le._match_movement_talk(T(ok)), ok
    for no in ("go back", "go back to the previous song", "play go back home by someone"):
        assert not le._match_movement_talk(T(no)), no


def test_mail_summary_counts_and_flags_important(monkeypatch):
    import proactive_engine
    from tools import email_tools
    mails = [{"uid": "1", "subject": "Exam schedule", "sender": '"Dr. Rao" <rao@uni.edu>', "snippet": ""},
             {"uid": "2", "subject": "50% off", "sender": "shop@x.com", "snippet": ""}]
    monkeypatch.setattr(email_tools, "is_email_configured", lambda: True)
    monkeypatch.setattr(email_tools, "list_unread", lambda max_count=10: mails)
    monkeypatch.setattr(proactive_engine, "_important_emails", lambda m: [(m[0], "personal")])
    assert briefing_engine._get_mail_summary() == \
        "2 unread emails. 1 looks important; the first is from Dr. Rao: Exam schedule."
    monkeypatch.setattr(email_tools, "list_unread", lambda max_count=10: [])
    assert briefing_engine._get_mail_summary() == ""
    monkeypatch.setattr(email_tools, "is_email_configured", lambda: False)
    assert briefing_engine._get_mail_summary() == ""


def test_messages_section_comes_before_calendar():
    secs = briefing_engine._collect_sections("morning", {}, "", 0, "One meeting.", "Low battery.", "",
                                             mail_summary="2 unread emails.")
    assert [n for n, _ in secs] == ["ALERTS", "MESSAGES", "CALENDAR"]


def test_due_reminder_reaches_the_notch(monkeypatch):
    import cron_engine
    import memory_engine
    import shared
    events, done = [], []
    monkeypatch.setattr(shared.event_queue, "put", events.append)
    monkeypatch.setattr(memory_engine, "get_due_tasks", lambda: [{"id": 7, "task": "call mom"}])
    monkeypatch.setattr(memory_engine, "complete_task", done.append)
    monkeypatch.setattr(cron_engine, "_telegram_available", False)
    engine = cron_engine.AlfredCronEngine()
    monkeypatch.setattr(engine, "_safe_speak", lambda msg, priority="System": True)
    engine.check_database_reminders()
    assert {"type": "reminder", "value": "call mom"} in events
    assert done == [7]
    shared.push_reminder("   ")                       # nothing to show: no event
    assert len([e for e in events if e["type"] == "reminder"]) == 1
