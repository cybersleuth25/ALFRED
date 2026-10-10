"""
Telegram Push Notification Module for Alfred.
==============================================
Any module in Alfred can import this and send proactive alerts to the user's phone:

    from telegram_notifier import send_alert, send_photo_alert
    send_alert("Battery critically low at 12%, sir!")
    send_photo_alert("C:/path/to/screenshot.png", "Your PC screen right now, sir.")

This module works independently of the Telegram bot polling loop.
"""

import os
import asyncio
import threading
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


async def _send_message_async(text: str):
    """Send a text message to the user's Telegram chat."""
    bot = _get_bot()
    if not bot or not TELEGRAM_CHAT_ID:
        return False
    try:
        await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=text)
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
        with open(filepath, 'rb') as photo:
            await bot.send_photo(chat_id=TELEGRAM_CHAT_ID, photo=photo, caption=caption)
        return True
    except Exception as e:
        print(f"[Telegram Notifier] Photo send failed: {e}")
        return False


# =============================================
# PUBLIC API — Call these from anywhere in Alfred
# =============================================

def send_alert(text: str) -> bool:
    """
    Send a text notification to the user's phone via Telegram.
    Safe to call from any thread. Returns True on success.
    """
    try:
        print(f"[Telegram Notifier] Pushing alert: {text[:60]}...")
        return _run_async(_send_message_async(text))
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
        return _run_async(_send_photo_async(filepath, caption))
    except Exception as e:
        print(f"[Telegram Notifier] Photo alert failed: {e}")
        return False


def is_available() -> bool:
    """Check if the Telegram notifier is properly configured."""
    return bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID and not TELEGRAM_BOT_TOKEN.startswith("your_"))
