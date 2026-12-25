"""24 December: the Wi-Fi blinked during a refresh, and he told people all day that the calendar had expired."""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import llm_engine
import proactive_engine as pe
import shared
from tools import calendar_tools as c


@pytest.fixture
def signed_in(monkeypatch, tmp_path):
    token = tmp_path / "token.json"
    past = (datetime.utcnow() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    token.write_text(json.dumps({"token": "old", "refresh_token": "r", "client_id": "i", "client_secret": "s", "token_uri": "https://oauth2.googleapis.com/token",
                                 "scopes": c.SCOPES, "expiry": past}))
    monkeypatch.setattr(c, "TOKEN_PATH", str(token))
    monkeypatch.setattr(c, "SIGN_IN_ENDS", tmp_path / "ends.json")
    return token


def _google_says(monkeypatch, status, **answer):
    from google.auth.transport import requests as transport

    def reply(self, *a, **k):
        if status is None:
            from google.auth.exceptions import TransportError
            raise TransportError("NameResolutionError: getaddrinfo failed")
        return SimpleNamespace(status=status, headers={}, data=json.dumps(answer).encode())
    monkeypatch.setattr(transport.Request, "__call__", reply)


def test_no_internet_for_a_moment_is_not_expired(monkeypatch, signed_in):
    _google_says(monkeypatch, None)
    assert c._get_service() is None
    assert c.unreachable() and c._known_auth_error() is None and c.get_calendar_auth_status()["ok"]
    said = c.get_calendar_events("today")
    assert "can't reach Google" in said and "still signed in" in said and "expired" not in said
    _google_says(monkeypatch, 200, access_token="new", expires_in=3600)
    assert c._get_service() is not None                 # and by itself it is back


def test_really_signed_out(monkeypatch, signed_in):
    _google_says(monkeypatch, 400, error="invalid_grant", error_description="Token has been expired or revoked.")
    assert c._get_service() is None
    assert c._known_auth_error() and not c.get_calendar_auth_status()["ok"]
    said = c.get_calendar_events("today")
    assert "signed me out" in said and "sign in to my calendar" in said
    assert "python" not in said and ".py" not in said   # it is read aloud


def test_he_knows_when_it_will_end_and_says_so_the_day_before(monkeypatch, signed_in):
    _google_says(monkeypatch, 200, access_token="new", expires_in=3600, refresh_token_expires_in=20 * 3600)
    assert c._get_service() is not None
    assert 19 < (c.sign_in_ends() - datetime.now()).total_seconds() / 3600 < 21
    alert, = pe._sign_in_alerts(datetime.now())
    assert "sign in to my calendar" in alert["line"] and alert["key"].startswith("signin:")
    # Signed in again: that date belonged to the old sign-in
    token = json.loads(signed_in.read_text())
    signed_in.write_text(json.dumps({**token, "refresh_token": "another"}))
    assert c.sign_in_ends() is None and pe._sign_in_alerts(datetime.now()) == []


def test_in_production_there_is_no_end(monkeypatch, signed_in):
    c.SIGN_IN_ENDS.write_text(json.dumps({"ends": time.time() + 999, "token": c._token_mark("r")}))
    _google_says(monkeypatch, 200, access_token="new", expires_in=3600)
    c._get_service()
    assert c.sign_in_ends() is None and "Testing" not in c.get_calendar_auth_status()["detail"]


@pytest.mark.parametrize("text, wants", [("sign in to my calendar", True), ("log in to google calendar again", True), ("reconnect my calendar", True), ("Fix my calendar", True), ("my calendar needs to sign in", True),
                                         ("No, I said sign into my calendar.", True), ("log into my calendar", True), ("to my calendar", False),
                                         ("what's on my calendar", False), ("sign in to github", False), ("add it to my calendar", False)])
def test_signing_in_by_asking(monkeypatch, text, wants):
    monkeypatch.setattr(c, "sign_in", lambda: "I've opened Google's page.")
    reply = llm_engine._route_calendar_sign_in(llm_engine._Turn(text, time.time()))
    assert (reply == "I've opened Google's page.") is wants


def test_the_page_opens_once_and_he_says_when_it_is_done(monkeypatch, signed_in, tmp_path):
    started, spoken = [], []

    class Process:
        def __init__(self, args, **k):
            started.append(args)

        def poll(self):
            return None

        def wait(self, timeout):
            signed_in.write_text(signed_in.read_text() + " ")
            __import__("os").utime(signed_in, (1, 1))
    monkeypatch.setattr(c, "CREDENTIALS_PATH", str(signed_in))
    monkeypatch.setattr(c, "_signing_in", None)
    monkeypatch.setattr(c.subprocess, "Popen", Process)
    monkeypatch.setattr(shared, "safe_speak", lambda line, author="": spoken.append(line))
    assert "opened" in c.sign_in() and "already open" in c.sign_in() and len(started) == 1
    for _ in range(100):
        if spoken:
            break
        time.sleep(0.02)
    assert spoken == ["That's your calendar back. Thank you."]


def _service(monkeypatch, calendars, fail=()):
    inserted = []

    class Events:
        def list(self, calendarId, **k):
            def execute():
                if calendarId in fail:
                    raise OSError("no")
                return {"items": calendars.get(calendarId, [])}
            return SimpleNamespace(execute=execute)

        def insert(self, calendarId, body):
            inserted.append(body)
            return SimpleNamespace(execute=lambda: {"id": "new"})
    service = SimpleNamespace(events=Events, calendarList=lambda: SimpleNamespace(list=lambda: SimpleNamespace(execute=lambda: {"items": [{"id": i} for i in calendars]})),
                              calendars=lambda: SimpleNamespace(get=lambda calendarId: SimpleNamespace(execute=lambda: {"timeZone": "Asia/Kolkata"})))
    monkeypatch.setattr(c, "_get_service", lambda: service)
    return inserted


def test_reading_leaves_out_holidays_and_tells_nothing_from_no_answer(monkeypatch):
    timed = {"id": "1", "summary": "WT test", "start": {"dateTime": "2026-12-24T10:00:00+05:30"}, "end": {"dateTime": "2026-12-24T11:00:00+05:30"}}
    birthday = {"id": "2", "summary": "Zain Birthday ", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}, "recurringEventId": "x"}
    calendars = {"primary": [timed, birthday], "in#holiday@group": [{"id": "3", "summary": "Christmas", "start": {"date": "2026-12-25"}, "end": {"date": "2026-12-26"}}]}
    _service(monkeypatch, calendars)
    now = datetime.now().astimezone()
    found = c.events_between(now, now)
    assert [(e["summary"], e["all_day"], e["birthday"]) for e in found] == [("WT test", False, False), ("Zain Birthday ", True, True)]
    assert [e["summary"] for e in c.list_upcoming_events()] == ["WT test"]
    _service(monkeypatch, {"primary": []})
    assert c.events_between(now, now) == []
    _service(monkeypatch, calendars, fail=("primary", "in#holiday@group"))
    assert c.events_between(now, now) is None and c.list_upcoming_events() == []


def test_adding_with_and_without_a_time(monkeypatch, signed_in):
    inserted = _service(monkeypatch, {"primary": []})
    c.add_event("DBMS test", datetime(2026, 12, 28, 10), 150, remind_minutes=[60])
    c.add_event("Viva", datetime(2026, 12, 28), all_day=True, remind_minutes=[240])
    assert inserted[0]["start"]["dateTime"].startswith("2026-12-28T10:00") and inserted[0]["end"]["dateTime"].startswith("2026-12-28T12:30")
    assert inserted[0]["reminders"]["overrides"] == [{"method": "popup", "minutes": 60}]
    assert (inserted[1]["start"], inserted[1]["end"]) == ({"date": "2026-12-28"}, {"date": "2026-12-29"})
    assert "successfully scheduled" in c.create_calendar_event("Meeting", "tomorrow at 4pm") and "reminders" not in inserted[2]


def test_the_sign_in_script_tells_people_how_to_make_it_last():
    text = Path(c.BASE_DIR, "google_calendar_auth.py").read_text(encoding="utf-8")
    assert "In production" in text and "7 days" in text
