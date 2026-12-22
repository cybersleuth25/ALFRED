"""How he replies: nothing invented, nothing parroted from old chats, no help-desk filler."""
import time
from datetime import datetime, timedelta

import pytest

import llm_engine
import memory_engine
import persona_engine
import shared


def _mem(content, category="conversation", day="2026-12-08"):
    return {"content": content, "category": category, "created_at": f"{day}T10:00:00", "similarity": 0.7}


def test_his_own_old_replies_are_not_shown_back_to_him(monkeypatch):
    monkeypatch.setattr(memory_engine, "search_memories", lambda q, top_k=3: [
        _mem("User asked: shut ur self down. Alfred responded: Understood, sir. I will cease responding now."),
        _mem("User asked: the mass general to. Alfred responded: Could you clarify what you need, sir?"),
        _mem("User asked: play something romantic. Alfred responded: Playing romantic music, sir."),
    ])
    lines = llm_engine._memory_lines("shut ur self down!", "Mr. X")
    assert lines == ['2026-12-08, Mr. X said: "play something romantic"']


def test_screen_text_never_crowds_out_real_memories(monkeypatch):
    screen = [_mem(f"Screen content: @ <P & junk {i} " + "x" * 900, "screen_memory") for i in range(9)]
    monkeypatch.setattr(memory_engine, "search_memories", lambda q, top_k=3: screen + [_mem("Exam on Friday", "fact")])
    lines = llm_engine._memory_lines("when is my exam", "Mr. X")
    assert "Exam on Friday" in lines[0]
    assert len(lines) == 2 and "garbled OCR" in lines[1] and len(lines[1]) < 320


def test_prompt_says_when_nothing_is_known_and_lists_pending_tasks():
    text = llm_engine._chat_context_sections("what should I work on tonight?", "Mr. X")
    assert "none recorded" in text
    memory_engine.add_task("finish the lab report")
    assert "finish the lab report" in llm_engine._chat_context_sections("what should I work on tonight?", "Mr. X")


def test_old_chat_is_not_loaded_as_the_current_conversation():
    memory_engine.save_conversation_turn("user", "from just now")
    conn = memory_engine._get_connection()
    conn.execute("INSERT INTO conversation_history (role, content, created_at) VALUES (?, ?, ?)",
                 ("user", "from last week", (datetime.now() - timedelta(days=7)).isoformat()))
    conn.commit()
    conn.close()
    assert [t["content"] for t in memory_engine.load_recent_history(20, max_age_minutes=30)] == ["from just now"]
    assert len(memory_engine.load_recent_history(20)) == 2


@pytest.mark.parametrize("idle_minutes, kept", [(5, True), (45, False)])
def test_conversation_is_dropped_after_a_long_gap(monkeypatch, idle_minutes, kept):
    monkeypatch.setattr(llm_engine, "_conversation_history", [{"role": "user", "content": "old topic"}])
    monkeypatch.setattr(llm_engine, "_last_turn_at", time.time() - idle_minutes * 60)
    llm_engine.generate_response("hello")
    assert ("old topic" in [t["content"] for t in llm_engine._conversation_history]) is kept


@pytest.mark.parametrize("text, tool", [
    ("read my journal", "read_journal"), ("open the diary", "read_journal"), ("weather", "check_weather"),
    ("It is better to read the referred journals and books from the good publisher than the other people on the web", None),
    ("we were told to read journals", None),
])
def test_journals_in_a_sentence_do_not_open_the_diary(text, tool):
    assert llm_engine._detect_tool_shortcut(text) == tool


@pytest.mark.parametrize("name, honorific", [("jarvis", "sir"), ("alfred", "sir"), ("friday", "boss")])
def test_canned_replies_fit_the_persona(monkeypatch, name, honorific):
    persona_engine.load_all_personas()
    persona = persona_engine._personas_cache[name]
    monkeypatch.setattr(persona_engine, "get_active_persona", lambda: persona)
    for text in ["hi", "how are u?", "thank you", "good morning", "who are you", "what can you do", "hello Jarvis"]:
        for _ in range(6):
            reply = llm_engine._get_canned_response(text)
            assert reply and "{" not in reply and "!" not in reply
            assert honorific == "sir" or "sir" not in reply.split()


class _Stream:
    def __init__(self, *tokens):
        self.tokens = tokens

    def create(self, **_):
        from types import SimpleNamespace as N
        return [N(choices=[N(delta=N(content=t))]) for t in self.tokens]


def _client(create):
    from types import SimpleNamespace as N
    return N(chat=N(completions=N(create=create)))


def test_ignore_tag_tacked_onto_an_answer_is_not_spoken():
    said = []
    reply = llm_engine._stream_chat_reply(_client(_Stream("[MOOD: calm] Start with the lab report.", "[IGNORE]").create), "m", [], said.append)
    assert reply == "Start with the lab report." and "[IGNORE]" not in " ".join(said)
    assert llm_engine._stream_chat_reply(_client(_Stream("[MOOD: calm] [IGNORE]").create), "m", [], said.append) == "[IGNORE]"


def test_stock_offers_are_neither_shown_nor_spoken():
    said = []
    reply = llm_engine._stream_chat_reply(
        _client(_Stream("[MOOD: calm] Doing well, sir. ", "How may I", " assist you today?").create), "m", [], said.append)
    assert reply == "Doing well, sir." and said == ["Doing well, sir."]
    for keep in ["Let me know the exam date and I'll plan around it.", "How may I help?", "Anything due tomorrow?"]:
        assert llm_engine._drop_stock_offer(keep) == keep


def test_offer_hung_on_a_sentence_is_trimmed():
    said = []
    reply = llm_engine._stream_chat_reply(_client(_Stream(
        "[MOOD: calm] I trust it was productive; let me know if there\u2019s anything you\u2019d like help with.").create), "m", [], said.append)
    assert reply == "I trust it was productive." and said == ["I trust it was productive."]


def test_let_me_know_closer_is_dropped():
    text = "Congratulations, sir. If you need any help with the paperwork, just let me know."
    assert llm_engine._drop_stock_offer(text) == "Congratulations, sir."


@pytest.mark.parametrize("text, is_query", [("my exam is tomorrow", False), ("my schedule tomorrow", True), ("anything tomorrow", True)])
def test_telling_him_about_a_date_is_not_a_calendar_question(text, is_query):
    assert bool(llm_engine._match_calendar_date(llm_engine._Turn(text, time.time(), None))) is is_query


def test_rate_limited_model_falls_back_and_total_failure_is_admitted(monkeypatch):
    def down(**_):
        raise RuntimeError("429")
    good = _client(_Stream("Evening, sir.").create)
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (_client(down), "big") if smart else (good, "small"))
    assert llm_engine.generate_response("i had a long day at college") == "Evening, sir."
    monkeypatch.setattr(shared, "get_brain", lambda smart=False: (_client(down), "big" if smart else "small"))
    said = []
    reply = llm_engine.generate_response("i had a long day at college", tts_callback=said.append)
    assert "can't reach" in reply and said == [reply]
