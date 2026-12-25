"""
Google Calendar Tool for JARVIS / Alfred.
=========================================
Provides bidirectional synchronization with Google Calendar and Samsung Calendar.
Supports:
- Querying events for today, tomorrow, specific dates (e.g. 'Oct 15', 'Monday'), or ranges.
- Creating events with flexible natural time parsing ('tomorrow at 4pm', 'in 2 hours', 'Monday at 10am').
- Deleting/cancelling events by name or ID.
- Multi-calendar support (reads primary + shared calendars from other Gmail accounts).

Requires OAuth 2.0 authorization.
Run `python google_calendar_auth.py` once to authorize.
"""

import os
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone, time as dt_time
from pathlib import Path
from typing import Optional, List, Dict, Any

# Scopes required for read and write calendar access
SCOPES = ['https://www.googleapis.com/auth/calendar']

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_PATH = os.path.join(BASE_DIR, "token.json")
CREDENTIALS_PATH = os.path.join(BASE_DIR, "credentials.json")


REAUTH_COMMAND = r"venv\Scripts\python google_calendar_auth.py"

# Set when Google itself says the sign-in is over. Keyed to the token file's mtime so a
# fresh `google_calendar_auth.py` run clears it without a restart, and so a dead token
# isn't retried (and re-logged) on every call.
_auth_error: Optional[str] = None
_auth_error_mtime: Optional[float] = None
# What Google answers when signing in again is the only way out. Anything else (no internet, a hiccup at
# Google) passes by itself: on 24 December the Wi-Fi dropped for a moment during a refresh, that was
# remembered as "expired", and he told people so for the rest of the day.
_SIGNED_OUT = ("invalid_grant", "invalid_client", "unauthorized_client", "deleted_client")
_unreachable_at = 0.0
_refresh_lock = threading.Lock()

# When Google will end the sign-in, if it said so. It does only while the project is in "Testing" on the
# Google Cloud console: seven days, whatever we do. A "Personal mode" project, or one "In production", has no such end.
SIGN_IN_ENDS = Path.home() / ".alfred" / "calendar_sign_in.json"
_HOW_TO_SIGN_IN = "Say \"sign in to my calendar\" and I'll open the page for you."


def _token_mtime() -> Optional[float]:
    try:
        return os.path.getmtime(TOKEN_PATH)
    except OSError:
        return None


def _known_auth_error() -> Optional[str]:
    """Returns the remembered auth failure if token.json hasn't changed since."""
    global _auth_error, _auth_error_mtime
    if _auth_error is not None and _token_mtime() != _auth_error_mtime:
        _auth_error = None
        _auth_error_mtime = None
    return _auth_error


def _record_auth_error(err: Exception) -> None:
    global _auth_error, _auth_error_mtime, _unreachable_at
    msg = str(err)
    if not any(code in msg for code in _SIGNED_OUT):
        _unreachable_at = time.time()
        print(f"[Calendar] Couldn't reach Google ({type(err).__name__}: {msg[:120]}). Still signed in, so I'll try again next time.")
        return
    reason = ("Google Calendar token has expired or been revoked" if "invalid_grant" in msg
              else f"Google Calendar refused the sign-in ({msg[:120]})")
    _auth_error = reason
    _auth_error_mtime = _token_mtime()
    print(f"[Calendar] {reason}. Re-authorise by running: {REAUTH_COMMAND}")


def unreachable() -> bool:
    """The last try failed on the way to Google, a moment ago: no answer, which is not "no events"."""
    return time.time() - _unreachable_at < 120


def why_not() -> str:
    """Why there is no calendar just now, to be said aloud."""
    if not os.path.exists(TOKEN_PATH):
        return f"Your Google Calendar isn't connected yet. {_HOW_TO_SIGN_IN}"
    if _known_auth_error():
        return f"Google has signed me out of your calendar. {_HOW_TO_SIGN_IN}"
    return "I can't reach Google just now, so I can't see your calendar. I'm still signed in, so it should be back in a moment."


def _token_mark(refresh_token) -> str:
    return hashlib.sha256((refresh_token or "").encode()).hexdigest()[:12]


def _note_when_it_ends(refresh_token, seconds) -> None:
    try:
        if seconds:
            SIGN_IN_ENDS.parent.mkdir(parents=True, exist_ok=True)
            SIGN_IN_ENDS.write_text(json.dumps({"ends": time.time() + float(seconds), "token": _token_mark(refresh_token)}), encoding="utf-8")
        else:
            SIGN_IN_ENDS.unlink(missing_ok=True)
    except (OSError, ValueError) as e:
        print(f"[Calendar] Couldn't note when the sign-in ends: {e}")


def sign_in_ends() -> Optional[datetime]:
    """When Google will end this sign-in, or None if it hasn't said so."""
    try:
        note = json.loads(SIGN_IN_ENDS.read_text(encoding="utf-8"))
        token = json.loads(Path(TOKEN_PATH).read_text(encoding="utf-8"))
        return datetime.fromtimestamp(note["ends"]) if note["token"] == _token_mark(token.get("refresh_token")) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _refresh(creds) -> None:
    """Like creds.refresh, and also hears how long the sign-in has left, which the library throws away."""
    from google.auth.transport.requests import Request
    ends_in = [None]

    class Listening(Request):
        def __call__(self, *args, **kwargs):
            response = super().__call__(*args, **kwargs)
            try:
                ends_in[0] = json.loads(response.data).get("refresh_token_expires_in")
            except Exception:
                pass
            return response

    creds.refresh(Listening())
    part = f"{TOKEN_PATH}.part"         # a whole file or none: other threads read it at any moment
    with open(part, "w", encoding="utf-8") as token_file:
        token_file.write(creds.to_json())
    os.replace(part, TOKEN_PATH)
    _note_when_it_ends(creds.refresh_token, ends_in[0])


# ── Signing in again, without a terminal ──

_signing_in: Optional[subprocess.Popen] = None


def sign_in() -> str:
    """Opens Google's sign-in page in the browser. The user signs in there; he says so when it is done."""
    global _signing_in
    if _signing_in is not None and _signing_in.poll() is None:
        return "The Google page is already open in your browser. Sign in there and I'll do the rest."
    if not os.path.exists(CREDENTIALS_PATH) and not os.getenv("GOOGLE_CLIENT_ID"):
        return "I can't open it: the credentials file from Google is missing from my folder. The notes at the top of google calendar auth say how to get it."
    before = _token_mtime()
    _signing_in = subprocess.Popen(
        [sys.executable, "-u", os.path.join(BASE_DIR, "google_calendar_auth.py")], cwd=BASE_DIR, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    threading.Thread(target=_see_it_through, args=(_signing_in, before), daemon=True, name="CalendarSignIn").start()
    return "I've opened Google's page in your browser. Choose your account and allow the calendar. If it says the app isn't verified, that's only me: press Advanced, then continue."


def _see_it_through(process, before, patience: float = 300):
    import shared
    try:
        process.wait(timeout=patience)
    except subprocess.TimeoutExpired:
        process.kill()
    if _token_mtime() == before:
        shared.push_log("The calendar sign-in wasn't finished. Say \"sign in to my calendar\" to try again.", "System")
        return
    SIGN_IN_ENDS.unlink(missing_ok=True)
    print("[Calendar] Signed in again.")
    shared.safe_speak("That's your calendar back. Thank you.")


def get_calendar_auth_status() -> Dict[str, Any]:
    """Cheap, offline auth status for health checks (no network calls)."""
    if not os.path.exists(TOKEN_PATH):
        return {"ok": False, "detail": "Google Calendar is not linked (no token.json)."}
    err = _known_auth_error()
    if err:
        return {"ok": False, "detail": f"{err}."}
    if not is_calendar_authenticated():
        return {"ok": False, "detail": "token.json is unreadable or has no refresh token."}
    ends = sign_in_ends()
    if ends:
        return {"ok": True, "detail": f"Google Calendar linked. Google ends this sign-in on {ends.strftime('%A %d %B').replace(' 0', ' ')}, "
                                      "because the project is in Testing mode on the Google Cloud console."}
    return {"ok": True, "detail": "Google Calendar linked."}


def is_calendar_authenticated() -> bool:
    """Returns True if a valid or refreshable token is present."""
    if not os.path.exists(TOKEN_PATH) or _known_auth_error():
        return False
    try:
        from google.oauth2.credentials import Credentials
        creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
        return creds is not None and (creds.valid or bool(creds.refresh_token))
    except Exception:
        return False


def _get_service():
    """Builds and returns the Google Calendar API service with automatic token refresh."""
    if not os.path.exists(TOKEN_PATH) or _known_auth_error():
        return None

    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        with _refresh_lock:
            creds = Credentials.from_authorized_user_file(TOKEN_PATH, SCOPES)
            if creds and creds.expired and creds.refresh_token:
                try:
                    _refresh(creds)
                except Exception as e:
                    _record_auth_error(e)
                    return None

        if creds and creds.valid:
            return build('calendar', 'v3', credentials=creds, cache_discovery=False)
        return None
    except Exception as e:
        print(f"[Calendar] Error initializing Google Calendar service: {e}")
        return None


def _format_event_time(dt_iso: str) -> str:
    """Formats an ISO datetime or date string into a user-friendly string."""
    try:
        # Check if full date string (all-day event)
        if len(dt_iso) == 10 and dt_iso.count('-') == 2:
            event_date = datetime.strptime(dt_iso, "%Y-%m-%d").date()
            today = datetime.now().date()
            if event_date == today:
                return "All day today"
            elif event_date == today + timedelta(days=1):
                return "All day tomorrow"
            return event_date.strftime("%a, %b %d (All day)")

        clean_iso = dt_iso.replace('Z', '+00:00')
        dt = datetime.fromisoformat(clean_iso)
        if dt.tzinfo:
            dt = dt.astimezone()

        today = datetime.now().date()
        if dt.date() == today:
            return f"Today at {dt.strftime('%I:%M %p').lstrip('0')}"
        elif dt.date() == today + timedelta(days=1):
            return f"Tomorrow at {dt.strftime('%I:%M %p').lstrip('0')}"
        else:
            return dt.strftime("%a, %b %d at %I:%M %p").replace(" 0", " ")
    except Exception:
        return dt_iso


def _parse_time_input(time_str: str) -> datetime:
    """
    Parses flexible human datetime formats into a datetime object.
    Supports:
    - 'tomorrow at 4pm', 'tomorrow 16:00', 'tomorrow at 10:30 am'
    - 'today at 5pm', 'today 5:30pm'
    - 'Monday at 10am', 'Friday at 3pm'
    - 'in 2 hours', 'in 45 minutes', 'in 3 days'
    - 'Oct 15 at 3pm', '2026-10-15 14:00'
    - '4pm', '14:30' (assumes today, or tomorrow if time has passed)
    """
    now = datetime.now()
    raw = time_str.strip()
    clean = raw.lower().replace("p.m.", "pm").replace("a.m.", "am").replace("p.m", "pm").replace("a.m", "am")

    # 1. Relative offset expressions: "in 2 hours", "in 30 mins", "in 1 day"
    m_rel = re.search(r'\bin\s+(\d+)\s*(mins?|minutes?|hours?|hrs?|h\b|days?|d\b)', clean)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        if 'min' in unit:
            return now + timedelta(minutes=val)
        elif 'hour' in unit or 'hr' in unit or unit == 'h':
            return now + timedelta(hours=val)
        elif 'day' in unit or unit == 'd':
            return now + timedelta(days=val)

    # 2. Weekday matching (e.g., "Monday at 3pm", "this Friday at 10am")
    weekdays = {
        'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
        'friday': 4, 'saturday': 5, 'sunday': 6
    }
    for day_name, day_idx in weekdays.items():
        if day_name in clean:
            days_ahead = (day_idx - now.weekday()) % 7
            if days_ahead == 0 and "next" in clean:
                days_ahead = 7
            elif days_ahead == 0:
                # If today is Monday and time passed, next week
                pass
            target_date = (now + timedelta(days=days_ahead if days_ahead > 0 else 7)).date()
            # Strip weekday word and "next", "this", "on", "at"
            rem = re.sub(rf'\b(next|this|on|at|{day_name})\b', ' ', clean).strip()
            time_part = _parse_clock_time(rem) or dt_time(hour=9, minute=0)
            return datetime.combine(target_date, time_part)

    # 3. "tomorrow" handling (e.g. "tomorrow at 4pm", "tomorrow 16:00", "tomorrow")
    if "tomorrow" in clean:
        target_date = (now + timedelta(days=1)).date()
        rem = clean.replace("tomorrow", " ").replace("at", " ").replace("for", " ").strip()
        time_part = _parse_clock_time(rem) or dt_time(hour=9, minute=0)
        return datetime.combine(target_date, time_part)

    # 4. "today" handling (e.g. "today at 5pm", "today 17:00")
    if "today" in clean:
        target_date = now.date()
        rem = clean.replace("today", " ").replace("at", " ").replace("for", " ").strip()
        time_part = _parse_clock_time(rem) or dt_time(hour=(now.hour + 1) % 24, minute=0)
        return datetime.combine(target_date, time_part)

    # 5. Dateutil parser with fuzzy matching
    try:
        from dateutil import parser
        cleaned_str = re.sub(r'\b(at|on|for)\b', ' ', raw, flags=re.IGNORECASE).strip()
        parsed = parser.parse(cleaned_str, default=now, fuzzy=True)
        # If user only specified a time that has already passed today, push to tomorrow
        has_date_spec = any(w in clean for w in [
            'jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec',
            '202', 'tomorrow', 'today', 'yesterday'
        ]) or re.search(r'\d{1,2}[/-]\d{1,2}', clean)
        if not has_date_spec and parsed < now:
            parsed = parsed + timedelta(days=1)
        return parsed
    except Exception:
        pass

    # 6. Time-only fallback ("4pm", "16:00", "4:30 pm")
    t = _parse_clock_time(clean)
    if t:
        parsed = datetime.combine(now.date(), t)
        if parsed < now:
            parsed = parsed + timedelta(days=1)
        return parsed

    raise ValueError(f"Could not understand date/time: '{time_str}'. Try e.g. 'tomorrow at 4pm' or 'Monday at 10am'.")


def _parse_clock_time(text: str) -> Optional[dt_time]:
    """Helper to extract clock time like 4pm, 4:30pm, 16:00, 10 am from string."""
    clean = text.strip().lower().replace("p.m.", "pm").replace("a.m.", "am").replace("p.m", "pm").replace("a.m", "am")
    
    # Check 12-hour with am/pm (e.g., 4:30 pm, 4pm, 11:15am)
    m12 = re.search(r'(\d{1,2})(?::(\d{2}))?\s*(am|pm)', clean)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2)) if m12.group(2) else 0
        ampm = m12.group(3)
        if ampm == 'pm' and hour < 12:
            hour += 12
        elif ampm == 'am' and hour == 12:
            hour = 0
        return dt_time(hour=hour, minute=minute)

    # Check 24-hour time (e.g., 14:00, 09:30)
    m24 = re.search(r'\b([01]?\d|2[0-3]):([0-5]\d)\b', clean)
    if m24:
        return dt_time(hour=int(m24.group(1)), minute=int(m24.group(2)))

    # Check single number if context implies hour: e.g. "at 4"
    m_hour = re.search(r'\b(\d{1,2})\b', clean)
    if m_hour:
        h = int(m_hour.group(1))
        if 1 <= h <= 24:
            # Default to daytime/afternoon for small numbers
            if 1 <= h <= 6:
                h += 12
            return dt_time(hour=h % 24, minute=0)

    return None


def _resolve_query_time_range(query_date: str = "", days: int = 1):
    """
    Resolves start and end ISO timestamps for calendar queries.
    Handles 'today', 'tomorrow', 'yesterday', weekday names ('Monday'),
    specific dates ('Oct 15', '2026-10-15'), or relative days.
    """
    now = datetime.now()
    clean = query_date.strip().lower()

    if not clean or clean == "today":
        start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = (start_dt + timedelta(days=max(1, days) - 1)).replace(hour=23, minute=59, second=59)
        date_label = "today" if days == 1 else f"the next {days} days"
        return start_dt, end_dt, date_label

    if clean == "tomorrow":
        start_dt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = (start_dt + timedelta(days=max(1, days) - 1)).replace(hour=23, minute=59, second=59)
        date_label = "tomorrow"
        return start_dt, end_dt, date_label

    if clean == "yesterday":
        start_dt = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = start_dt.replace(hour=23, minute=59, second=59)
        date_label = "yesterday"
        return start_dt, end_dt, date_label

    # Check weekday name (e.g. "Monday", "this Friday")
    weekdays = {'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3, 'friday': 4, 'saturday': 5, 'sunday': 6}
    for wname, wday in weekdays.items():
        if wname in clean:
            offset = (wday - now.weekday()) % 7
            if offset == 0 and "next" in clean:
                offset = 7
            target = (now + timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = target.replace(hour=23, minute=59, second=59)
            date_label = target.strftime("%A, %b %d")
            return target, end_dt, date_label

    # Specific date parsing via dateutil
    try:
        from dateutil import parser
        parsed = parser.parse(query_date, default=now, fuzzy=True)
        start_dt = parsed.replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = (start_dt + timedelta(days=max(1, days) - 1)).replace(hour=23, minute=59, second=59)
        date_label = start_dt.strftime("%A, %b %d")
        return start_dt, end_dt, date_label
    except Exception:
        pass

    # Fallback to next N days
    start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_dt = (start_dt + timedelta(days=max(1, days))).replace(hour=23, minute=59, second=59)
    return start_dt, end_dt, f"the next {days} days"


def get_calendar_events(query_date: str = "", days: int = 1, max_results: int = 20) -> str:
    """
    Fetches upcoming calendar events for a specific date, date description, or day count.
    Supports queries across primary and secondary/shared Gmail accounts!

    Parameters:
    - query_date: Date to inspect (e.g. 'today', 'tomorrow', 'Monday', 'Oct 15', '2026-10-15'). Leave empty for today.
    - days: Number of days to include starting from the query_date (default 1).
    - max_results: Maximum events to return (default 20).
    """
    try:
        days = int(days)
        max_results = int(max_results)
    except Exception:
        days = 1
        max_results = 20

    start_dt, end_dt, date_label = _resolve_query_time_range(query_date, days)
    import plans_engine
    also = plans_engine.also_between(start_dt, end_dt)      # what they told him and didn't want written down

    service = _get_service()
    if not service:
        return f"{why_not()} {also}".strip()

    # Convert to UTC ISO format for API
    local_tz = datetime.now().astimezone().tzinfo
    time_min = start_dt.astimezone(timezone.utc).isoformat()
    time_max = end_dt.astimezone(timezone.utc).isoformat()

    try:
        # Retrieve all accessible calendars (Primary + shared calendars from other Gmail accounts)
        calendar_ids = ['primary']
        try:
            cal_list_resp = service.calendarList().list().execute()
            for cal in cal_list_resp.get('items', []):
                cal_id = cal.get('id')
                if cal_id and cal_id != 'primary' and cal.get('selected', True):
                    # Skip holiday spam if desired, or include all
                    calendar_ids.append(cal_id)
        except Exception:
            pass

        all_items = []
        seen_ids = set()

        for cal_id in calendar_ids:
            try:
                events_result = service.events().list(
                    calendarId=cal_id,
                    timeMin=time_min,
                    timeMax=time_max,
                    maxResults=max_results,
                    singleEvents=True,
                    orderBy='startTime'
                ).execute()
                for item in events_result.get('items', []):
                    item_id = item.get('id')
                    if item_id and item_id not in seen_ids:
                        seen_ids.add(item_id)
                        all_items.append(item)
            except Exception:
                continue

        if not all_items:
            return f"Your calendar is empty for {date_label}. {also}" if also else f"You have no events scheduled for {date_label}."

        # Sort all items by start time
        def _get_sort_key(item):
            st = item.get('start', {})
            return st.get('dateTime') or st.get('date') or ''

        all_items.sort(key=_get_sort_key)
        all_items = all_items[:max_results]

        lines = [f"Here is your schedule for {date_label}:"]
        for idx, event in enumerate(all_items, 1):
            summary = event.get('summary', 'Untitled Event')
            start = event.get('start', {}).get('dateTime', event.get('start', {}).get('date', ''))
            time_formatted = _format_event_time(start)
            location = event.get('location')
            meet_link = event.get('hangoutLink')

            line = f"{idx}. {summary} — {time_formatted}"
            if location:
                line += f" ({location})"
            elif meet_link:
                line += f" [Google Meet]"
            lines.append(line)
        if also:
            lines.append(also)

        return "\n".join(lines)
    except Exception as e:
        return f"Error retrieving calendar events for {date_label}: {e}"


def events_between(start: datetime, end: datetime, max_results: int = 50) -> Optional[List[Dict[str, Any]]]:
    """
    What is in the calendars between two moments (aware datetimes), for his own use, not for speaking:
    [{"id", "summary", "start", "end": aware datetimes, "all_day", "location", "meet", "recurring", "birthday"}].
    None when he couldn't look, which is not the same as [] for nothing there. Public holidays are left out.
    """
    service = _get_service()
    if not service:
        return None
    calendar_ids = ['primary']
    try:
        for cal in service.calendarList().list().execute().get('items', []):
            if cal.get('id') and cal['id'] != 'primary' and cal.get('selected', True) and '#holiday@' not in cal['id']:
                calendar_ids.append(cal['id'])
    except Exception:
        pass
    out, seen, answered = [], set(), False
    for cal_id in calendar_ids:
        try:
            items = service.events().list(
                calendarId=cal_id, timeMin=start.isoformat(), timeMax=end.isoformat(),
                maxResults=max_results, singleEvents=True, orderBy='startTime',
            ).execute().get('items', [])
            answered = True
        except Exception:
            continue
        for item in items:
            if item.get('id') in seen or item.get('status') == 'cancelled':
                continue
            seen.add(item.get('id'))
            try:
                times = [_event_moment(item.get(k, {})) for k in ('start', 'end')]
            except ValueError:
                continue
            if times[0] is None:
                continue
            out.append({
                "id": item.get('id'),
                "summary": item.get('summary', 'Untitled event'),
                "start": times[0],
                "end": times[1] or times[0],
                "all_day": 'date' in item.get('start', {}),
                "location": item.get('location', ''),
                "meet": bool(item.get('hangoutLink')),
                "recurring": bool(item.get('recurringEventId')),
                "birthday": item.get('eventType') == 'birthday' or bool(re.search(r"\bbirthday\b", item.get('summary', ''), re.IGNORECASE)),
            })
    if not answered:
        global _unreachable_at
        _unreachable_at = time.time()
        return None
    out.sort(key=lambda e: e["start"])
    return out


def _event_moment(when: Dict[str, str]) -> Optional[datetime]:
    if when.get('dateTime'):
        return datetime.fromisoformat(when['dateTime'].replace('Z', '+00:00'))
    return datetime.fromisoformat(when['date']).astimezone() if when.get('date') else None


def list_upcoming_events(hours: int = 6, max_results: int = 20) -> List[Dict[str, Any]]:
    """
    Structured upcoming events (for proactive_engine, not for speaking), as in events_between.
    All-day events are skipped. Returns [] when the calendar isn't linked or the request fails.
    """
    now = datetime.now(timezone.utc)
    return [e for e in events_between(now, now + timedelta(hours=hours), max_results) or [] if not e["all_day"]]


_cached_user_timezone = None


def _get_primary_timezone(service) -> str:
    """Retrieves and caches the user's primary calendar IANA timezone (e.g. 'Asia/Kolkata')."""
    global _cached_user_timezone
    if _cached_user_timezone:
        return _cached_user_timezone
    try:
        cal_meta = service.calendars().get(calendarId='primary').execute()
        tz = cal_meta.get('timeZone')
        if tz and "/" in tz:
            _cached_user_timezone = tz
            return _cached_user_timezone
    except Exception:
        pass
    return "Asia/Kolkata"


def add_event(title: str, start: datetime, minutes: int = 60, all_day: bool = False, remind_minutes=(),
              description: str = "", location: str = "") -> Dict[str, Any]:
    """Puts one event in the primary calendar and returns it as Google saved it. Raises if it couldn't.
    remind_minutes: how long before (for a whole day: before its midnight); none means the calendar's usual reminder."""
    service = _get_service()
    if not service:
        raise ConnectionError(why_not())
    body: Dict[str, Any] = {'summary': title, 'description': description}
    if location:
        body['location'] = location
    if all_day:
        body['start'] = {'date': start.date().isoformat()}
        body['end'] = {'date': (start.date() + timedelta(days=1)).isoformat()}
    else:
        if start.tzinfo is None:
            start = start.astimezone()
        user_tz = _get_primary_timezone(service)
        body['start'] = {'dateTime': start.isoformat(), 'timeZone': user_tz}
        body['end'] = {'dateTime': (start + timedelta(minutes=minutes)).isoformat(), 'timeZone': user_tz}
    if remind_minutes:
        body['reminders'] = {'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': int(m)} for m in remind_minutes]}
    return service.events().insert(calendarId='primary', body=body).execute()


def create_calendar_event(
    title: str,
    start_time: str,
    duration_minutes: int = 60,
    description: str = "",
    location: str = "",
    all_day: bool = False
) -> str:
    """
    Creates a new event on your Google Calendar (syncs with Samsung Calendar).
    
    Parameters:
    - title: Event title/summary (e.g. 'Meeting with Alex')
    - start_time: Start date/time (e.g. 'tomorrow at 4pm', 'Monday at 10am', '2026-10-05 14:00')
    - duration_minutes: Duration in minutes (default 60)
    - description: Optional event notes
    - location: Optional location or meeting link
    - all_day: True when the user gave a day but no time
    """
    try:
        duration_minutes = int(duration_minutes)
    except Exception:
        duration_minutes = 60
    all_day = str(all_day).strip().lower() in ("true", "1", "yes")

    if not os.path.exists(TOKEN_PATH) or _known_auth_error():
        return why_not()
    try:
        start_dt = _parse_time_input(start_time)
    except Exception as e:
        return f"Failed to parse event time: {e}"

    try:
        add_event(title, start_dt, duration_minutes, all_day, (), description, location)
    except ConnectionError as e:
        return str(e)
    except Exception as e:
        return f"Error creating calendar event: {e}"
    if all_day:
        day = start_dt.strftime("%A, %b %d").replace(" 0", " ")
        return f"Event '{title}' has been successfully scheduled for {day} (all day) on your Google & Samsung Calendar."
    time_str = start_dt.strftime("%A, %b %d at %I:%M %p").replace(" 0", " ")
    return f"Event '{title}' has been successfully scheduled for {time_str} ({duration_minutes} minutes) on your Google & Samsung Calendar."


def delete_calendar_event(query: str) -> str:
    """
    Deletes an event from Google Calendar matching a title or event ID.
    Searches upcoming events for matching title.
    """
    service = _get_service()
    if not service:
        return why_not()

    query_clean = query.strip().lower()

    now = datetime.now(timezone.utc).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(days=60)).isoformat()

    try:
        events_result = service.events().list(
            calendarId='primary',
            timeMin=now,
            timeMax=future,
            maxResults=50,
            singleEvents=True
        ).execute()

        items = events_result.get('items', [])
        match = None
        for item in items:
            summary = item.get('summary', '').lower()
            event_id = item.get('id', '')
            if query_clean == event_id.lower() or query_clean in summary:
                match = item
                break

        if not match:
            try:
                service.events().delete(calendarId='primary', eventId=query.strip()).execute()
                return f"Event with ID '{query}' deleted successfully."
            except Exception:
                return f"Could not find an upcoming event matching '{query}' to delete."

        target_id = match['id']
        target_summary = match.get('summary', 'Untitled')
        target_start = _format_event_time(match.get('start', {}).get('dateTime', match.get('start', {}).get('date', '')))

        service.events().delete(calendarId='primary', eventId=target_id).execute()
        return f"Event '{target_summary}' ({target_start}) has been removed from your calendar."
    except Exception as e:
        return f"Error deleting calendar event: {e}"


def get_today_events_summary() -> str:
    """
    Generates a concise 1-sentence schedule summary for the morning briefing or status checks.
    Returns empty string if no events or unlinked.
    """
    import plans_engine
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    also = plans_engine.also_between(midnight, midnight + timedelta(hours=23, minutes=59))
    service = _get_service()
    if not service:
        return also

    try:
        local_now = datetime.now()
        start_of_day = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
        end_of_day = local_now.replace(hour=23, minute=59, second=59, microsecond=999999).astimezone(timezone.utc).isoformat()

        events_result = service.events().list(
            calendarId='primary',
            timeMin=start_of_day,
            timeMax=end_of_day,
            maxResults=10,
            singleEvents=True,
            orderBy='startTime'
        ).execute()

        items = events_result.get('items', [])
        if not items:
            return also or "No scheduled calendar events for today."

        count = len(items)
        first_event = items[0]
        first_title = first_event.get('summary', 'an event')
        first_start = first_event.get('start', {}).get('dateTime', '')
        time_part = ""
        if first_start:
            dt = datetime.fromisoformat(first_start.replace('Z', '+00:00')).astimezone()
            time_part = f" at {dt.strftime('%I:%M %p').lstrip('0')}"

        if count == 1:
            said = f"You have 1 calendar event today: '{first_title}'{time_part}."
        elif count == 2:
            second_title = items[1].get('summary', 'an event')
            said = f"You have 2 events today: '{first_title}'{time_part} and '{second_title}'."
        else:
            said = f"You have {count} events on your schedule today, beginning with '{first_title}'{time_part}."
        return f"{said} {also}".strip()
    except Exception as e:
        print(f"[Calendar] Briefing summary error: {e}")
        return ""


def detect_schedule_conflicts(date_str: str = "today") -> str:
    """
    Analyzes events for a given day and detects any double-bookings or overlapping events.
    """
    service = _get_service()
    if not service:
        return why_not()

    try:
        start_dt, end_dt, date_label = _resolve_query_time_range(date_str, 1)
        time_min = start_dt.astimezone(timezone.utc).isoformat()
        time_max = end_dt.astimezone(timezone.utc).isoformat()

        events_result = service.events().list(
            calendarId='primary',
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy='startTime'
        ).execute()

        items = events_result.get('items', [])
        timed_events = []
        for it in items:
            start_dt_str = it.get('start', {}).get('dateTime')
            end_dt_str = it.get('end', {}).get('dateTime')
            if start_dt_str and end_dt_str:
                s = datetime.fromisoformat(start_dt_str.replace('Z', '+00:00')).astimezone()
                e = datetime.fromisoformat(end_dt_str.replace('Z', '+00:00')).astimezone()
                timed_events.append((it.get('summary', 'Untitled Event'), s, e))

        if len(timed_events) < 2:
            return f"✅ No schedule conflicts detected for {date_label}."

        conflicts = []
        for i in range(len(timed_events) - 1):
            title1, s1, e1 = timed_events[i]
            title2, s2, e2 = timed_events[i + 1]
            if s2 < e1:
                # Overlap!
                conflicts.append(
                    f"⚠️ **Conflict Alert:**\n"
                    f"  • '{title1}' ({s1.strftime('%I:%M %p')} - {e1.strftime('%I:%M %p')})\n"
                    f"  • Overlaps with '{title2}' ({s2.strftime('%I:%M %p')} - {e2.strftime('%I:%M %p')})"
                )

        if not conflicts:
            return f"✅ Clean schedule! No overlapping meetings or conflicts for {date_label}."

        return f"🚨 **{len(conflicts)} Schedule Conflict(s) Detected for {date_label}:**\n\n" + "\n\n".join(conflicts)

    except Exception as e:
        return f"Error checking schedule conflicts: {e}"


def find_focus_slots(date_str: str = "today", min_minutes: int = 60) -> str:
    """
    Finds open blocks of uninterrupted time for deep work/study between 9:00 AM and 8:00 PM.
    """
    service = _get_service()
    if not service:
        return why_not()

    try:
        start_dt, end_dt, date_label = _resolve_query_time_range(date_str, 1)
        time_min = start_dt.astimezone(timezone.utc).isoformat()
        time_max = end_dt.astimezone(timezone.utc).isoformat()

        events_result = service.events().list(
            calendarId='primary',
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy='startTime'
        ).execute()

        items = events_result.get('items', [])
        day_start = start_dt.replace(hour=9, minute=0, second=0, microsecond=0).astimezone()
        day_end = start_dt.replace(hour=20, minute=0, second=0, microsecond=0).astimezone()


        busy_blocks = []
        for it in items:
            s_str = it.get('start', {}).get('dateTime')
            e_str = it.get('end', {}).get('dateTime')
            if s_str and e_str:
                s = datetime.fromisoformat(s_str.replace('Z', '+00:00')).astimezone()
                e = datetime.fromisoformat(e_str.replace('Z', '+00:00')).astimezone()
                busy_blocks.append((max(s, day_start), min(e, day_end)))

        busy_blocks.sort(key=lambda x: x[0])

        # Merge overlapping busy blocks
        merged_busy = []
        for b_start, b_end in busy_blocks:
            if not merged_busy:
                merged_busy.append([b_start, b_end])
            else:
                last_end = merged_busy[-1][1]
                if b_start <= last_end:
                    merged_busy[-1][1] = max(last_end, b_end)
                else:
                    merged_busy.append([b_start, b_end])

        # Find gaps between merged busy blocks
        free_slots = []
        current_pointer = day_start
        for b_start, b_end in merged_busy:
            if b_start > current_pointer:
                duration_m = int((b_start - current_pointer).total_seconds() // 60)
                if duration_m >= min_minutes:
                    free_slots.append((current_pointer, b_start, duration_m))
            current_pointer = max(current_pointer, b_end)

        if current_pointer < day_end:
            duration_m = int((day_end - current_pointer).total_seconds() // 60)
            if duration_m >= min_minutes:
                free_slots.append((current_pointer, day_end, duration_m))

        if not free_slots:
            return f"📅 Schedule for {date_label} is tightly packed with no uninterrupted {min_minutes}m focus blocks."

        lines = [f"🎯 **Recommended Deep Work & Focus Slots for {date_label}**:\n"]
        for s, e, dur in free_slots:
            hours = dur // 60
            mins = dur % 60
            dur_str = f"{hours}h {mins}m" if hours else f"{mins}m"
            lines.append(f"• **{s.strftime('%I:%M %p')} – {e.strftime('%I:%M %p')}** ({dur_str} uninterrupted block)")

        return "\n".join(lines)

    except Exception as e:
        return f"Error finding focus slots: {e}"

