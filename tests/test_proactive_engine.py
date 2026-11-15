import types
from datetime import datetime, timedelta, timezone

import pytest

import shared
import proactive_engine as pe


@pytest.fixture
def engine(monkeypatch):
    spoken, sent = [], []
    monkeypatch.setattr(pe, "_announced", set())
    monkeypatch.setattr(pe, "_events", [])
    monkeypatch.setattr(pe, "_events_at", 0.0)
    monkeypatch.setattr(pe, "_email_baseline", None)
    monkeypatch.setattr(pe, "_email_seen", set())
    monkeypatch.setattr(pe, "_email_at", 0.0)
    monkeypatch.setattr(pe, "_last_normal_at", 0.0)
    monkeypatch.setattr(pe, "_email_high_uid", 0)
    monkeypatch.setattr(pe, "_mail_pending", {})
    monkeypatch.setattr(pe, "_spoke_at", 0.0)
    monkeypatch.setattr(pe, "_busy", lambda: False)
    monkeypatch.setattr(pe, "_compose", lambda alert: f"SAY: {alert['facts']}")
    monkeypatch.setattr(shared, "safe_speak", lambda line, author="": spoken.append(line) or True)
    monkeypatch.setattr(shared, "push_notification", lambda msg, author=None: sent.append(msg))
    monkeypatch.setattr(shared, "alfred_halted", False)
    monkeypatch.setattr(shared, "omega_active", False)
    monkeypatch.setattr(shared, "face_present", True)
    monkeypatch.setenv("ALFRED_QUIET_HOURS", "0-0")
    persona = types.SimpleNamespace(display_name="Alfred", honorific="sir", personality_prompt="", get_title=lambda n: "Master Mihir")
    import persona_engine
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: persona)

    from tools import calendar_tools, email_tools
    state = types.SimpleNamespace(events=[], unread=[], spoken=spoken, sent=sent)
    monkeypatch.setattr(calendar_tools, "list_upcoming_events", lambda hours=3: state.events)
    monkeypatch.setattr(email_tools, "is_email_configured", lambda: True)
    monkeypatch.setattr(email_tools, "list_unread", lambda max_count=10: state.unread)
    return state


def _event(mins, summary="Design review", eid="e1"):
    return {"id": eid, "summary": summary, "start": datetime.now(timezone.utc) + timedelta(minutes=mins), "location": "", "meet": True}


def test_meeting_heads_up_is_spoken_once(engine):
    engine.events = [_event(7)]
    pe._tick()
    pe._tick()
    assert len(engine.spoken) == 1 and "Design review" in engine.spoken[0] and "Google Meet" in engine.spoken[0]


def test_far_away_meeting_is_not_announced(engine):
    engine.events = [_event(45)]
    pe._tick()
    assert engine.spoken == []


def test_meeting_goes_to_telegram_when_owner_is_away(engine, monkeypatch):
    monkeypatch.setattr(shared, "face_present", False)
    monkeypatch.setattr(shared, "context_presence", "away")
    engine.events = [_event(5)]
    pe._tick()
    assert engine.spoken == [] and engine.sent and "Design review" in engine.sent[0]


def test_urgent_alert_waits_while_alfred_is_busy(engine, monkeypatch):
    engine.events = [_event(6)]
    monkeypatch.setattr(pe, "_busy", lambda: True)
    pe._tick()
    assert engine.spoken == []
    monkeypatch.setattr(pe, "_busy", lambda: False)
    pe._tick()
    assert len(engine.spoken) == 1


def test_mail_backlog_at_boot_is_never_announced(engine, monkeypatch):
    engine.unread = [{"uid": "1", "subject": "Old", "sender": "Prof. Rao", "snippet": ""}]
    monkeypatch.setattr(pe, "_important_emails", lambda mails: [(m, "deadline") for m in mails])
    pe._tick()
    assert engine.spoken == []


def test_new_important_mail_is_announced(engine, monkeypatch):
    monkeypatch.setattr(pe, "_important_emails", lambda mails: [(m, "deadline moved") for m in mails if "Rao" in m["sender"]])
    engine.unread = []
    pe._tick()                                   # baseline
    monkeypatch.setattr(pe, "_email_at", 0.0)
    engine.unread = [
        {"uid": "2", "subject": "Assignment 4", "sender": "Prof. Rao", "snippet": "moved to Friday"},
        {"uid": "3", "subject": "50% off", "sender": "Swiggy", "snippet": ""},
    ]
    pe._tick()
    assert len(engine.spoken) == 1 and "Prof. Rao" in engine.spoken[0]


def test_focus_mode_and_quiet_hours_block_normal_but_not_urgent(engine, monkeypatch):
    monkeypatch.setattr(shared, "omega_active", True)
    normal = {"key": "mail:9", "urgent": False, "kind": "email", "facts": "x", "telegram": "x"}
    urgent = {"key": "cal:9", "urgent": True, "kind": "calendar", "facts": "y", "telegram": "y"}
    assert pe._deliver(normal, datetime.now()) is True and engine.spoken == []   # dropped
    assert pe._deliver(urgent, datetime.now()) is True and engine.spoken == ["SAY: y"]


def test_normal_alerts_respect_the_cooldown(engine, monkeypatch):
    a = {"key": "mail:a", "urgent": False, "kind": "email", "facts": "a", "telegram": "a"}
    b = {"key": "mail:b", "urgent": False, "kind": "email", "facts": "b", "telegram": "b"}
    assert pe._deliver(a, datetime.now())
    assert pe._deliver(b, datetime.now()) is False   # held for a later tick
    assert engine.spoken == ["SAY: a"]


@pytest.mark.parametrize("spec,hour,quiet", [("23-7", 23, True), ("23-7", 3, True), ("23-7", 12, False), ("13-14", 13, True)])
def test_quiet_hours(spec, hour, quiet, monkeypatch):
    monkeypatch.setenv("ALFRED_QUIET_HOURS", spec)
    assert pe._quiet_hours(datetime(2026, 10, 15, hour, 30)) is quiet


def test_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ALFRED_PROACTIVE", "false")
    assert not pe._enabled()


def _mail(uid, sender="Prof. Rao", subject="Assignment 4"):
    return {"uid": str(uid), "subject": subject, "sender": sender, "snippet": ""}


def test_old_unread_mail_sliding_into_the_window_is_not_new(engine, monkeypatch):
    """list_unread shows only the newest unread; reading one reveals an older one, which is still backlog."""
    monkeypatch.setattr(pe, "_important_emails", lambda mails: [(m, "deadline") for m in mails])
    engine.unread = [_mail(50), _mail(49)]
    pe._tick()                                   # baseline
    monkeypatch.setattr(pe, "_email_at", 0.0)
    engine.unread = [_mail(50), _mail(12)]       # 49 was read, 12 (older) slid in
    pe._tick()
    assert engine.spoken == []
    monkeypatch.setattr(pe, "_email_at", 0.0)
    engine.unread = [_mail(51), _mail(50), _mail(12)]
    pe._tick()
    assert len(engine.spoken) == 1


def test_mail_alert_held_while_busy_is_delivered_later(engine, monkeypatch):
    monkeypatch.setattr(pe, "_important_emails", lambda mails: [(m, "deadline") for m in mails])
    pe._tick()                                   # baseline (empty inbox)
    monkeypatch.setattr(pe, "_email_at", 0.0)
    engine.unread = [_mail(7)]
    monkeypatch.setattr(pe, "_busy", lambda: True)
    pe._tick()
    assert engine.spoken == []
    monkeypatch.setattr(pe, "_busy", lambda: False)
    pe._tick()                                   # no new poll needed: the alert was queued
    pe._tick()
    assert len(engine.spoken) == 1 and "Prof. Rao" in engine.spoken[0]


def test_second_mail_waits_for_the_cooldown_instead_of_vanishing(engine, monkeypatch):
    monkeypatch.setattr(pe, "_important_emails", lambda mails: [(m, "deadline") for m in mails])
    pe._tick()
    monkeypatch.setattr(pe, "_email_at", 0.0)
    engine.unread = [_mail(8, subject="Second"), _mail(7, subject="First")]
    pe._tick()
    assert len(engine.spoken) == 1
    monkeypatch.setattr(pe, "_last_normal_at", 0.0)   # cooldown over
    pe._tick()
    assert len(engine.spoken) == 2


def test_sender_address_is_not_read_out(engine):
    assert pe._sender_name('"Dr. Rao" <rao@uni.edu>') == "Dr. Rao"
    assert pe._sender_name("rao@uni.edu") == "rao@uni.edu"


def test_invented_figures_are_not_grounded():
    facts = "'Design review' starts in 7 minutes (at 2:30 PM)."
    assert pe._grounded("Design review begins in 7 minutes, sir, at 2:30.", facts)
    assert pe._grounded("Design review begins in seven minutes, sir.", facts)
    assert not pe._grounded("Design review begins in 15 minutes, sir.", facts)
