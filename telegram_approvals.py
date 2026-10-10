"""
Telegram relay for Alfred's approval gate.
==========================================
When a risky tool call is parked in tools.core_tools, the user gets a Telegram message
with Allow / Deny (/ Always) buttons so they can answer away from the PC. The message is
edited with the outcome, or to "Answered on PC" / "Expired" when it ends some other way.

Wired up by telegram_bot.start_telegram_bot_loop(); kept separate so it imports cheaply.
"""

import asyncio
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from tools import core_tools

CALLBACK_PREFIX = "appr"
_DECISIONS = {"allow", "deny", "always"}
_MAX_RESULT_CHARS = 3000

_bot = None
_loop = None
_chat_id = None
_lock = None       # asyncio.Lock, created on the bot loop
_message = None    # {"id", "chat_id", "message_id", "summary", "expiry"} for the live request


def _allowed_user_id():
    return os.getenv("TELEGRAM_ALLOWED_USER_ID") or None


def install(bot, loop) -> bool:
    """Starts relaying approvals through `bot`, whose handlers run on `loop`."""
    global _bot, _loop, _chat_id
    chat_id = _allowed_user_id()
    if not chat_id:
        print("[Telegram Approvals] TELEGRAM_ALLOWED_USER_ID not set; approvals stay on the PC.")
        return False
    _bot, _loop, _chat_id = bot, loop, chat_id
    core_tools.add_approval_listener(_on_pending_changed)
    return True


def uninstall():
    global _bot, _loop, _chat_id, _lock, _message
    core_tools.remove_approval_listener(_on_pending_changed)
    _bot = _loop = _chat_id = _lock = _message = None


def _on_pending_changed(info):
    """core_tools listener: may run on any thread, so only schedule work on the bot loop."""
    loop = _loop
    if loop is None or loop.is_closed() or not _chat_id:
        return
    try:
        asyncio.run_coroutine_threadsafe(sync_pending(info), loop)
    except RuntimeError:
        pass  # loop shut down between the check and the call


def _get_lock():
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


def _keyboard(info):
    action_id = info["id"]
    row = [
        InlineKeyboardButton("✅ Allow", callback_data=f"{CALLBACK_PREFIX}:allow:{action_id}"),
        InlineKeyboardButton("❌ Deny", callback_data=f"{CALLBACK_PREFIX}:deny:{action_id}"),
    ]
    if info.get("can_always"):
        row.append(InlineKeyboardButton("♾️ Always", callback_data=f"{CALLBACK_PREFIX}:always:{action_id}"))
    return InlineKeyboardMarkup([row])


async def _edit(msg, status):
    try:
        await _bot.edit_message_text(
            chat_id=msg["chat_id"], message_id=msg["message_id"],
            text=f"🎩 {msg['summary']}\n\n{status}", reply_markup=None,
        )
    except Exception as e:
        print(f"[Telegram Approvals] Edit failed: {e}")


def _take_message():
    """Detaches the tracked message (and its expiry timer) so nothing else edits it."""
    global _message
    msg, _message = _message, None
    if msg and msg.get("expiry"):
        msg["expiry"].cancel()
    return msg


async def sync_pending(info):
    """Brings the Telegram message in line with the gate's pending call (`info` or None)."""
    global _message
    if _bot is None or not _chat_id:
        return
    async with _get_lock():
        current = _message
        if current and (info is None or info["id"] != current["id"]):
            _take_message()
            await _edit(current, "🖥️ Answered on PC" if info is None else "↪️ Replaced by a newer request")
        if info is None or (_message and _message["id"] == info["id"]):
            return
        try:
            sent = await _bot.send_message(
                chat_id=_chat_id,
                text=f"🎩 May I run: {info['summary']}? (expires in {info['expires_in']}s)",
                reply_markup=_keyboard(info),
            )
        except Exception as e:
            print(f"[Telegram Approvals] Send failed: {e}")
            return
        _message = {"id": info["id"], "chat_id": sent.chat_id, "message_id": sent.message_id,
                    "summary": info["summary"]}
        loop = asyncio.get_running_loop()
        _message["expiry"] = loop.call_later(
            info["expires_in"] + 1, lambda: loop.create_task(_expire(info["id"])))


async def _expire(action_id):
    """The gate times out silently, so the relay checks back once the TTL has passed."""
    async with _get_lock():
        if not _message or _message["id"] != action_id:
            return
        live = core_tools.pending_action_info()
        if live and live["id"] == action_id:
            return
        await _edit(_take_message(), "⌛ Expired")


def _parse(data):
    parts = (data or "").split(":")
    if len(parts) != 3 or parts[0] != CALLBACK_PREFIX or parts[1] not in _DECISIONS:
        return None, None
    try:
        return parts[1], int(parts[2])
    except ValueError:
        return None, None


def _run_decision(decision, action_id):
    if decision == "always":
        return core_tools.allow_pending_always(expected_id=action_id)
    word = "confirm" if decision == "allow" else "cancel"
    return core_tools.handle_confirmation_reply(word, expected_id=action_id)


async def handle_callback(update, context):
    """CallbackQueryHandler for the approval buttons."""
    query = update.callback_query
    user = update.effective_user
    allowed = _allowed_user_id()
    if not allowed or user is None or str(user.id) != allowed:
        print(f"[Telegram Approvals] ⚠️ UNAUTHORIZED approval attempt from User ID: {getattr(user, 'id', None)}")
        await query.answer("Unauthorized access.", show_alert=True)
        return

    decision, action_id = _parse(query.data)
    if decision is None:
        await query.answer("Unknown action.")
        return

    async with _get_lock():
        msg = _message if _message and _message["id"] == action_id else None
        if msg is None:
            await query.answer("That request is no longer pending.")
            return
        _take_message()  # we're answering it; the gate's resolve event must not overwrite our edit

    if decision == "deny":
        result = await asyncio.to_thread(_run_decision, decision, action_id)
        await query.answer("Denied.")
        await _edit(msg, "❌ Denied" if result is not None else "⌛ Expired")
        return

    await query.answer("Running…")
    await _edit(msg, "⏳ Running…")
    result = await asyncio.to_thread(_run_decision, decision, action_id)
    if result is None:
        await _edit(msg, "⌛ Expired")
        return
    label = "♾️ Always allowed" if decision == "always" else "✅ Allowed"
    result = str(result)
    if len(result) > _MAX_RESULT_CHARS:
        result = result[:_MAX_RESULT_CHARS] + "…"
    await _edit(msg, f"{label}\n\n{result}")
