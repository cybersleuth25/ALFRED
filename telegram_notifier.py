"""
Telegram Push Notification Module for Alfred.
==============================================
Any module in Alfred can import this and send proactive alerts to the user's phone:

    from telegram_notifier import send_alert, send_photo_alert
    send_alert("Battery critically low at 12%, sir!")
    send_photo_alert("C:/path/to/screenshot.png", "Your PC screen right now, sir.")

This module works independently of the Telegram bot polling loop.
"""

import collections
import os
import re
import html
import asyncio
import threading
import datetime
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_ALLOWED_USER_ID")

_bot_instance = None


def _get_bot():
    """Lazy-initialize a telegram.Bot singleton."""
    global _bot_instance
    if _bot_instance is None:
        try:
            from telegram import Bot
            if TELEGRAM_BOT_TOKEN and not TELEGRAM_BOT_TOKEN.startswith("your_"):
                _bot_instance = Bot(token=TELEGRAM_BOT_TOKEN)
            else:
                print("[Telegram Notifier] No valid bot token found.")
                return None
        except ImportError:
            print("[Telegram Notifier] python-telegram-bot not installed.")
            return None
        except Exception as e:
            print(f"[Telegram Notifier] Init failed: {e}")
            return None
    return _bot_instance


_loop = None
_loop_lock = threading.Lock()


def _get_loop():
    """One long-lived event loop on a daemon thread for every notifier call.

    The cached Bot's HTTP client binds to the loop it first ran on, so a fresh
    asyncio.run() loop per call failed with "Event loop is closed" from the 2nd send on."""
    global _loop
    with _loop_lock:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="TelegramNotifier").start()
        return _loop


def _run_async(coro, timeout: float = 30):
    """Run an async coroutine from synchronous code (any thread, even inside another loop)."""
    future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    try:
        return future.result(timeout=timeout)
    except Exception as e:
        future.cancel()
        print(f"[Telegram Notifier] Async execution failed: {e!r}")
        return None


# =============================================
# MESSAGE FORMATTING - consistent, structured cards
# =============================================

_SEVERITY = {
    "info":     ("ℹ️", "INFO"),
    "success":  ("✅", "DONE"),
    "warning":  ("⚠️", "WARNING"),
    "critical": ("🚨", "CRITICAL"),
}

# Leading emoji -> (severity, category)
_EMOJI_HINTS = {
    "⚠️": ("warning", None), "🚨": ("critical", None), "✅": ("success", None),
    "🔋": ("warning", "System"), "⏰": ("info", "Reminder"), "☀️": ("info", "Routine"),
    "🌙": ("info", "Routine"), "😴": ("warning", "Focus"), "📱": ("warning", "Focus"),
    "🖥️": ("warning", "Focus"), "📊": ("info", "Focus"), "📷": ("info", "Vision"),
}
_CRIT_WORDS = ("intruder", "breach", "tripwire", "unauthorized", "critical", "emergency")


def _esc(x) -> str:
    return html.escape(str(x), quote=False)


def format_message(title: str, body: str = "", *, severity: str = "info",
                   category: str = "Alfred", fields: dict | None = None) -> str:
    """Build a structured HTML card:

        🚨 <b>Title</b>
        <i>Category · CRITICAL</i>

        body text

        ▫️ <b>Key:</b> value
        ──────────
        🕒 14:32 · Mon 03 Nov
    """
    icon, label = _SEVERITY.get(severity, _SEVERITY["info"])
    lines = [f"{icon} <b>{_esc(title)}</b>", f"<i>{_esc(category)} · {label}</i>"]
    if body:
        lines += ["", _esc(body)]
    if fields:
        lines.append("")
        lines += [f"▫️ <b>{_esc(k)}:</b> {_esc(v)}" for k, v in fields.items() if v not in (None, "")]
    lines += ["", "──────────", f"🕒 {datetime.datetime.now().strftime('%H:%M · %a %d %b')}"]
    return "\n".join(lines)


def _parse_legacy(text: str):
    """Turn free-form strings other modules send into (title, body, severity, category, fields)."""
    text = (text or "").strip()
    severity, category = "info", "Alfred"

    tag = re.match(r"^\[([^\]]+)\]\s*", text)          # "[Author]" / "[Swarm Complete]"
    if tag:
        text = text[tag.end():]
        if "\n" in text and tag.group(1)[:1].isupper() and len(tag.group(1).split()) > 1:
            # "[Deep Research Swarm Complete]\nTopic: x" -> the tag IS the title
            body = text.strip()
            title = tag.group(1)
            fields = {k.strip(): v.strip() for k, v in re.findall(r"^\s*([A-Za-z][\w ]{1,24}):\s*(.+)$", body, re.M)}
            plain = "\n".join(l.strip() for l in body.splitlines() if l.strip() and not re.match(r"^\s*[A-Za-z][\w ]{1,24}:\s*.+$", l))
            return title, plain, "success" if "complete" in title.lower() else "info", "Alfred", fields
        category = tag.group(1)

    for emo, (sev, cat) in _EMOJI_HINTS.items():        # leading emoji
        if text.startswith(emo):
            severity = sev
            category = cat or category
            text = text[len(emo):].lstrip()
            break

    first, _, rest = text.partition("\n")
    m = re.match(r"^([A-Za-z][\w ]{2,40}?):\s+(.+)$", first)
    if m:                                               # "LABEL: rest"
        title, body = m.group(1).strip(), (m.group(2) + ("\n" + rest if rest else "")).strip()
        if title.lower().endswith("mode"):              # "Focus Mode: Absence detected! ..."
            category = title
            head, sep, tail = body.partition("! ")
            title, body = (head + "!", tail) if sep else (body[:50], "")
    else:
        title, body = first.strip(), rest.strip()

    if title.isupper() and len(title) > 3:
        title = title.title()
    if len(title) > 80:                                 # long one-liner -> short title + full body
        full = title
        title = title[:77].rstrip() + "…"
        body = full + ("\n" + body if body else "")

    fields, rest_lines = {}, []                         # "Key: value" lines -> fields
    for ln in body.splitlines():
        kv = re.match(r"^\s*([A-Za-z][\w ]{1,24}):\s*(.+)$", ln)
        if kv:
            fields[kv.group(1).strip()] = kv.group(2).strip()
        elif ln.strip():
            rest_lines.append(ln.strip())
    body = "\n".join(rest_lines)

    if any(w in text.lower() for w in _CRIT_WORDS):
        severity = "critical"
    return title, body, severity, category, fields


async def _send_message_async(text: str):
    """Send a text message to the user's Telegram chat."""
    bot = _get_bot()
    if not bot or not TELEGRAM_CHAT_ID:
        return False
    # Telegram caps messages at 4096 chars; split on line boundaries
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > 4000:
            line, spill = line[:4000], line[4000:]
            chunks.append(line)
            line = spill
        if len(cur) + len(line) + 1 > 4000:
            chunks.append(cur)
            cur = ""
        cur += ("\n" if cur else "") + line
    if cur:
        chunks.append(cur)
    try:
        for chunk in chunks:
            try:
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=chunk, parse_mode="HTML",
                                       disable_web_page_preview=True)
            except Exception as e:
                if "parse entities" not in str(e).lower():
                    raise
                # malformed markup: resend as plain text with tags stripped
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=re.sub(r"</?[a-z]+>", "", chunk))
        return True
    except Exception as e:
        print(f"[Telegram Notifier] Send failed: {e}")
        return False


async def _send_photo_async(filepath: str, caption: str = ""):
    """Send a photo to the user's Telegram chat."""
    bot = _get_bot()
    if not bot or not TELEGRAM_CHAT_ID:
        return False
    try:
        try:
            with open(filepath, 'rb') as photo:
                await bot.send_photo(chat_id=TELEGRAM_CHAT_ID, photo=photo, caption=caption,
                                     parse_mode="HTML" if caption else None)
        except Exception as e:
            if "parse entities" not in str(e).lower():
                raise
            # caption cut mid-tag by the 1024-char cap (or otherwise malformed): the photo still has to arrive
            with open(filepath, 'rb') as photo:
                await bot.send_photo(chat_id=TELEGRAM_CHAT_ID, photo=photo,
                                     caption=html.unescape(re.sub(r"</?[a-z]+>", "", caption)))
        return True
    except Exception as e:
        print(f"[Telegram Notifier] Photo send failed: {e}")
        return False


# =============================================
# PUBLIC API — Call these from anywhere in Alfred
# =============================================

_COOLDOWN = {"critical": 20.0, "warning": 60.0, "info": 60.0, "success": 60.0}
_last_sent: dict = {}      # (category, title) -> [timestamp, suppressed_count]
_cooldown_lock = threading.Lock()


def _throttle(key, severity: str):
    """Return (allow, suppressed_since_last). Repeats of one alert inside the cooldown are dropped."""
    import time
    now = time.monotonic()
    with _cooldown_lock:
        last = _last_sent.get(key)
        if last and now - last[0] < _COOLDOWN.get(severity, 60.0):
            last[1] += 1
            return False, 0
        suppressed = last[1] if last else 0
        _last_sent[key] = [now, 0]
        return True, suppressed


_MAX_PER_HOUR = int(os.getenv("TELEGRAM_MAX_PER_HOUR", "10"))
_hour = collections.deque()     # when each ordinary message of the last hour was sent
_held_back = 0


def _within_hourly_limit() -> tuple:
    """(allowed, held back since the last one). However many things go wrong at once, the phone stays usable."""
    global _held_back
    import time
    now = time.monotonic()
    with _cooldown_lock:
        while _hour and now - _hour[0] > 3600:
            _hour.popleft()
        if len(_hour) >= _MAX_PER_HOUR:
            _held_back += 1
            return False, 0
        _hour.append(now)
        held, _held_back = _held_back, 0
        return True, held


def notify(title: str, body: str = "", *, severity: str = "info", category: str = "Alfred",
           fields: dict | None = None, photo: str | None = None, dedupe: bool = True) -> bool:
    """Preferred API: send a structured card (optionally with a photo). Thread-safe.

    Repeats of the same (category, title) inside a short cooldown are dropped, and the next
    card that gets through says how many were suppressed. Pass dedupe=False to bypass.
    At most TELEGRAM_MAX_PER_HOUR (10) an hour; critical alerts and dedupe=False (reminders) always go."""
    if dedupe:
        # distinct incidents (different Incident id) are never merged, so a second USB/intruder event isn't lost
        allow, suppressed = _throttle((category, title, (fields or {}).get("Incident")), severity)
        if not allow:
            print(f"[Telegram Notifier] Suppressed repeat: {title}")
            return False
        if suppressed:
            fields = {**(fields or {}), "Suppressed": f"{suppressed} similar alert(s)"}
        if severity != "critical":
            allow, held = _within_hourly_limit()
            if not allow:
                print(f"[Telegram Notifier] Hourly limit reached; kept back: {title}")
                return False
            if held:
                fields = {**(fields or {}), "Not sent": f"{held} other message(s), over the hourly limit"}
    msg = format_message(title, body, severity=severity, category=category, fields=fields)
    if photo and os.path.exists(photo):
        return bool(_run_async(_send_photo_async(photo, msg[:1024])))  # caption cap
    return bool(_run_async(_send_message_async(msg)))


def send_alert(text: str) -> bool:
    """
    Send a notification to the user's phone via Telegram.
    Free-form text is auto-structured into a card (title / body / fields / severity).
    Safe to call from any thread. Returns True on success.
    """
    try:
        title, body, sev, cat, fields = _parse_legacy(text)
        print(f"[Telegram Notifier] Pushing alert: {title[:60]}")
        return notify(title, body, severity=sev, category=cat, fields=fields)
    except Exception as e:
        print(f"[Telegram Notifier] Alert failed: {e}")
        return False


def send_photo_alert(filepath: str, caption: str = "") -> bool:
    """
    Send a photo with optional caption to the user's phone via Telegram.
    Safe to call from any thread. Returns True on success.
    """
    if not os.path.exists(filepath):
        print(f"[Telegram Notifier] File not found: {filepath}")
        return False
    try:
        print(f"[Telegram Notifier] Pushing photo: {filepath}")
        if caption:
            title, body, sev, cat, fields = _parse_legacy(caption)
            return notify(title, body, severity=sev, category=cat, fields=fields, photo=filepath)
        return bool(_run_async(_send_photo_async(filepath, "")))
    except Exception as e:
        print(f"[Telegram Notifier] Photo alert failed: {e}")
        return False


def is_available() -> bool:
    """Check if the Telegram notifier is properly configured."""
    return bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and not TELEGRAM_BOT_TOKEN.startswith("your_"))
