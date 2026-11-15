import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import telegram_approvals
import telegram_notifier
from tools import core_tools

USER_ID = "42"


@pytest.fixture
def gated_tool(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(core_tools, "_ALWAYS_FILE", str(tmp_path / "always_allowed.json"))
    monkeypatch.setitem(core_tools.TOOL_REGISTRY, "run_terminal_command",
                        lambda command, cwd="": calls.append(command) or f"ran {command}")
    monkeypatch.setattr(core_tools, "_pending_action", None)
    return calls


@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_ID", USER_ID)
    fake = AsyncMock()
    fake.send_message.return_value = SimpleNamespace(chat_id=int(USER_ID), message_id=7)
    yield fake
    telegram_approvals.uninstall()


def run(coro_fn):
    """Runs coro_fn() on a fresh loop with the relay installed on that loop."""
    return asyncio.run(coro_fn())


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def park(bot, command="echo hi"):
    assert telegram_approvals.install(bot, asyncio.get_running_loop())
    core_tools.execute_tool("run_terminal_command", {"command": command})
    await settle()
    return core_tools.pending_action_info()["id"]


def callback(data, user_id=USER_ID):
    query = SimpleNamespace(data=data, answer=AsyncMock())
    return SimpleNamespace(callback_query=query, effective_user=SimpleNamespace(id=int(user_id))), query


def last_edit(bot):
    return bot.edit_message_text.await_args.kwargs["text"]


def test_pending_action_is_sent_with_buttons(gated_tool, bot):
    async def scenario():
        action_id = await park(bot)
        kwargs = bot.send_message.await_args.kwargs
        assert kwargs["chat_id"] == USER_ID
        assert kwargs["text"].startswith("🎩 May I run: run_terminal_command(command='echo hi')?")
        assert "expires in 1" in kwargs["text"]
        buttons = [b.callback_data for b in kwargs["reply_markup"].inline_keyboard[0]]
        assert buttons == [f"appr:allow:{action_id}", f"appr:deny:{action_id}", f"appr:always:{action_id}"]
    run(scenario)


def test_always_button_hidden_for_ineligible_tools(gated_tool, bot, monkeypatch):
    monkeypatch.setitem(core_tools.TOOL_REGISTRY, "delete_file", lambda path: "deleted")

    async def scenario():
        telegram_approvals.install(bot, asyncio.get_running_loop())
        core_tools.execute_tool("delete_file", {"path": "x"})
        await settle()
        labels = [b.text for b in bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard[0]]
        assert len(labels) == 2 and not any("Always" in t for t in labels)
    run(scenario)


def test_authorised_allow_runs_the_tool_and_edits_message(gated_tool, bot):
    async def scenario():
        action_id = await park(bot)
        update, query = callback(f"appr:allow:{action_id}")
        await telegram_approvals.handle_callback(update, None)
        await settle()
        assert gated_tool == ["echo hi"]
        assert not core_tools.has_pending_action()
        text = last_edit(bot)
        assert "✅ Allowed" in text and "ran echo hi" in text
        assert "Answered on PC" not in text
    run(scenario)


def test_authorised_deny_cancels(gated_tool, bot):
    async def scenario():
        action_id = await park(bot)
        update, _ = callback(f"appr:deny:{action_id}")
        await telegram_approvals.handle_callback(update, None)
        await settle()
        assert gated_tool == []
        assert not core_tools.has_pending_action()
        assert "❌ Denied" in last_edit(bot)
    run(scenario)


def test_authorised_always_trusts_the_call(gated_tool, bot):
    async def scenario():
        action_id = await park(bot)
        update, _ = callback(f"appr:always:{action_id}")
        await telegram_approvals.handle_callback(update, None)
        assert gated_tool == ["echo hi"]
        assert core_tools.always_allowed_count() == 1
        assert "Always allowed" in last_edit(bot)
    run(scenario)


def test_unauthorised_callback_is_rejected(gated_tool, bot):
    async def scenario():
        action_id = await park(bot)
        update, query = callback(f"appr:allow:{action_id}", user_id="666")
        await telegram_approvals.handle_callback(update, None)
        assert gated_tool == []
        assert core_tools.has_pending_action()
        query.answer.assert_awaited_once_with("Unauthorized access.", show_alert=True)
        bot.edit_message_text.assert_not_awaited()
    run(scenario)


def test_resolved_on_pc_edits_message(gated_tool, bot):
    async def scenario():
        await park(bot)
        assert core_tools.handle_confirmation_reply("confirm") == "ran echo hi"
        await settle()
        assert "Answered on PC" in last_edit(bot)
        assert bot.edit_message_text.await_args.kwargs["reply_markup"] is None
        # A late tap on the old button does nothing.
        update, query = callback("appr:allow:1")
        await telegram_approvals.handle_callback(update, None)
        assert gated_tool == ["echo hi"]
        query.answer.assert_awaited_once_with("That request is no longer pending.")
    run(scenario)


def test_stale_button_cannot_approve_a_newer_request(gated_tool, bot):
    async def scenario():
        old_id = await park(bot, "echo old")
        new_id = await park(bot, "echo new")
        assert new_id != old_id
        assert "Replaced" in bot.edit_message_text.await_args_list[0].kwargs["text"]
        update, _ = callback(f"appr:allow:{old_id}")
        await telegram_approvals.handle_callback(update, None)
        assert gated_tool == []
        assert core_tools.pending_action_info()["summary"] == "run_terminal_command(command='echo new')"
    run(scenario)


def test_expired_request_edits_message(gated_tool, bot, monkeypatch):
    async def scenario():
        action_id = await park(bot)
        real_time = time.time
        monkeypatch.setattr(core_tools.time, "time", lambda: real_time() + 10_000)
        await telegram_approvals._expire(action_id)
        assert "⌛ Expired" in last_edit(bot)
    run(scenario)


def test_nothing_sent_without_allowed_user(gated_tool, monkeypatch):
    monkeypatch.delenv("TELEGRAM_ALLOWED_USER_ID", raising=False)
    fake = AsyncMock()

    async def scenario():
        assert not telegram_approvals.install(fake, asyncio.get_running_loop())
        core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
        await settle()
        update, query = callback("appr:allow:1")
        await telegram_approvals.handle_callback(update, None)
        query.answer.assert_awaited_once_with("Unauthorized access.", show_alert=True)
    run(scenario)
    fake.send_message.assert_not_awaited()
    assert gated_tool == []


def test_listener_does_not_hold_pending_lock(gated_tool):
    seen = []

    def listener(info):
        # The gate's RLock must be free here so listeners can't stall it with I/O.
        acquired = core_tools._pending_lock._is_owned() if hasattr(core_tools._pending_lock, "_is_owned") else False
        seen.append((info is not None, acquired))

    core_tools.add_approval_listener(listener)
    try:
        core_tools.execute_tool("run_terminal_command", {"command": "echo hi"})
        core_tools.handle_confirmation_reply("cancel")
    finally:
        core_tools.remove_approval_listener(listener)
    assert seen == [(True, False), (False, False)]


# ── telegram_notifier: repeated sends must not hit "Event loop is closed" ──

def test_notifier_reuses_one_live_loop(monkeypatch, tmp_path):
    loops = []

    class FakeBot:
        async def send_message(self, chat_id, text, **kw):
            loops.append(asyncio.get_running_loop())

        async def send_photo(self, chat_id, photo, caption, **kw):
            loops.append(asyncio.get_running_loop())

    photo = tmp_path / "shot.png"
    photo.write_bytes(b"png")
    monkeypatch.setattr(telegram_notifier, "_get_bot", lambda: FakeBot())
    monkeypatch.setattr(telegram_notifier, "TELEGRAM_CHAT_ID", USER_ID)

    assert telegram_notifier.send_alert("one") is True
    assert telegram_notifier.send_photo_alert(str(photo), "two") is True
    assert telegram_notifier.send_alert("three") is True
    assert len(loops) == 3 and len(set(map(id, loops))) == 1
    assert not loops[0].is_closed()
