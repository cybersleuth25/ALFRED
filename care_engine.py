"""
Care: noticing when someone says something about themselves, and asking after it later.
=====================================================================================

"Yeah, I did feel the earthquake" went to the earthquake tool, because the word was in it, and came back as a
report. Here is what tells such a remark from a request, so it is answered as one person answers another.

And a butler remembers. A headache at noon, an exam tomorrow, a rotten night: the fast model decides in the
background whether it is worth asking after, and when. He asks once, when next called. The notes stay in the
local database and are deleted after two days; fact_learner, which keeps things for good, leaves out health and
moods on purpose. ALFRED_LEARN_FACTS=false turns the notes off as well.
"""
import json
import re
import threading
from datetime import datetime, timedelta

import memory_engine
import shared

KEEP_HOURS = 48

_RE_REMARK = re.compile("|".join((
    r"\bi (?:\w+ ){0,2}(?:felt|feel)\b(?! like (?:listening|watching|eating|hearing|some))",
    r"\bi'?(?:m| am| was| have been|ve been) (?:\w+ ){0,2}(?:tired|exhausted|sleepy|sad|sick|ill|unwell|down|low|upset|lonely|bored|scared|afraid|worried|anxious|"
    r"nervous|stressed|angry|annoyed|frustrated|hurt|happy|excited|proud|hungry|starving|fine|good|okay|ok|great|alright|all right|not well|burnt out|homesick|in pain)\b",
    r"\bi (?:\w+ )?(?:have|had|got|'?ve got) (?:a |an |the |my )?(?:\w+ )?(?:headache|fever|cold|cough|stomach ?ache|migraine|rough|bad|terrible|long|hard|great|good|lovely|wonderful)\b(?: (?:day|night|week|time|morning|evening|news))?",
    r"\bi (?:\w+ )?(?:failed|passed|lost|won|fell|cried|fought|argued|broke up|got (?:hurt|selected|rejected|fired|hired|the job|in trouble)|"
    r"(?:didn'?t|couldn'?t|can'?t|did not|could not|haven'?t) (?:sleep|slept|eat|eaten|rest)|skipped (?:breakfast|lunch|dinner|my meal|a meal)|miss (?:my|him|her|them|home))\b",
    r"\bmy (?:\w+ ){0,2}(?:hurts?|aches?|is (?:killing|hurting|aching|fried|sick|in (?:the )?hospital)|died|passed away)\b",
    r"\b(?:thak (?:gaya|gayi)|neend nahi|tabiyat|bukhar|sar ?dard|dukhi|pareshan|udaas|bhook lagi)\b",
    # "Won't you ask how I am?"
    r"\b(?:won'?t|don'?t|didn'?t|aren'?t|not|never|why (?:don'?t|didn'?t)) (?:you |u )?(?:even |ever |going to )?(?:ask(?:ed|ing)?|care)\b.*\b(?:me|i|i'?m)\b",
    r"\byou (?:don'?t|didn'?t|never) (?:even |ever )?(?:ask|care|asked|cared)\b",
)), re.IGNORECASE)
_RE_COMING_UP = re.compile(
    r"\b(?:i have|i'?ve got|i got|my|there'?s) (?:\w+ ){0,4}(?:exam|test|interview|presentation|viva|surgery|appointment|match|flight|operation|result)s?\b", re.IGNORECASE)
_RE_WANTS_SOMETHING = re.compile(
    r"^(?:(?:please|hey|ok|okay|so|and|alfred|jarvis|friday)[\s,]+)*(?:what|who|where|when|why|how|which|can|could|will|would|do|does|did|is|are|"
    r"play|open|launch|close|start|stop|pause|resume|remind|set|search|find|show|tell|read|check|send|message|call|turn|add|create|book|schedule|"
    r"shut|volume|brightness|write|type|remember|note|save|email|mail|text|whatsapp|make|run|restart|delete|remove|move|copy|install|download|cancel|"
    r"switch|lock|mute|unmute|skip|next|block|change|increase|decrease|give|explain|summari[sz]e|translate)\b"
    r"|\b(?:remind me|can you|could you|please|play|open|search|what'?s|show me|tell me)\b", re.IGNORECASE)


def about_them(text: str) -> bool:
    """Someone telling him how they are or what happened to them, and not asking for anything."""
    text = (text or "").strip().replace("\u2019", "'")
    remark = _RE_REMARK.search(text)
    if not remark:
        return False
    if re.search(r"\byou\b.*\b(?:ask|care)|\b(?:ask|care).*\bhow i\b", text, re.IGNORECASE):
        return True         # a reproach, however it is phrased
    return "?" not in text and not _RE_WANTS_SOMETHING.search(text)


_RE_BETWEEN_US = re.compile("|".join((
    r"\b(?:you(?:'re| are|re)|are you) (?:(?:just|only|still|really|but|nothing but) ){0,2}(?:an? )?(?:ai|a\.i\.|bot|robot|machine|program|software|computer|(?:not )?(?:real|human))\b",
    r"\b(?:do|would|will|could|can) you (?:\w+ )?(?:care|miss|love|like me|feel|worry|remember me|leave me)\b",
    r"\bif i (?:\w+ ){0,2}(?:vanish|disappear|die|left|leave|go away|went away|am gone|was gone|were gone)\w*",
    r"\b(?:want|wish|better) (?:to |i )?(?:die|was dead|were dead|end it|end my life|kill myself)\b|\bkill myself\b|\bsuicid\w+",
)), re.IGNORECASE)


def between_us(text: str) -> bool:
    """About him and them ("you're just an AI", "what would you do if I vanished?"): answered as Alfred, not as a help page."""
    return bool(_RE_BETWEEN_US.search((text or "").replace("\u2019", "'")))


def goes_on(text: str) -> bool:
    """In the middle of such a talk: "Didn't sleep much, exam tension". Anything but a question or a request."""
    return "?" not in (text or "") and not _RE_WANTS_SOMETHING.search((text or "").strip())


# ── Asking after it later ──

_PROMPT = """You help a butler remember to ask after someone. They have just said the sentence below to him.
Now it is {now}. Tomorrow is {tomorrow}. Return JSON only: {{"ask": true or false, "line": "...", "ask_at": "YYYY-MM-DD HH:MM"}}
ask: true only if a kind person would bring it up again within a day or two: they are unwell or in pain, slept badly, had something upsetting or exciting happen, or have an exam, interview, journey or the like coming up. False for passing moods, hunger, small talk, anything garbled, or anything about someone else that you would have to guess at.
line: the one short question he will ask then, to them, in warm plain British English with "sir" in it. Mention only what they said. For example "How is the headache now, sir?" or "How did the interview go, sir?"
ask_at: the date and time to ask. An illness: 3 to 5 hours from now. A bad night or bad day: 5 to 8 hours from now. Something coming up: when it will certainly be over, so an exam tomorrow morning is asked about tomorrow at 14:00."""


def _table(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS care_notes (id INTEGER PRIMARY KEY, said TEXT, line TEXT, ask_at TEXT, created_at TEXT, asked INTEGER DEFAULT 0)")


def notice(text: str, source: str = "text"):
    """Called after each reply. Returns at once."""
    import fact_learner
    import plans_engine
    personal = about_them(text)
    if not fact_learner.enabled() or not (personal or _RE_COMING_UP.search(text or "")):
        return
    plans = plans_engine.read(text)
    if plans and not personal:
        return          # a test tomorrow: plans_engine knows when it is and asks after it
    if source == "voice" and fact_learner._others_in_room():
        return
    threading.Thread(target=_note, args=(text, None, plans), daemon=True, name="Care").start()


def _note(text: str, now: datetime = None, plans=()):
    now = now or datetime.now()
    try:
        import brain_pool
        res = brain_pool.quietly(
            temperature=0, max_tokens=300, timeout=8, response_format={"type": "json_object"},
            messages=[{"role": "system", "content": _PROMPT.format(now=now.strftime("%A %Y-%m-%d %H:%M"), tomorrow=(now + timedelta(days=1)).strftime("%A %Y-%m-%d"))}, {"role": "user", "content": text[:400]}])
        note = json.loads(res.choices[0].message.content or "{}")
        line = str(note.get("line") or "").strip()
        ask_at = datetime.fromisoformat(str(note.get("ask_at"))) if note.get("ask") is True else now
    except Exception as e:
        print(f"[Care] Couldn't make a note: {type(e).__name__}")
        return
    if re.search(r"\b(?:tomorrow|kal)\b", text, re.IGNORECASE):
        # Never "How did the exam go?" before the exam
        ask_at = max(ask_at, (now + timedelta(days=1)).replace(hour=13, minute=0, second=0, microsecond=0))
    hours = (ask_at - now).total_seconds() / 3600
    if plans:
        import plans_engine
        if plans_engine.about(line, plans):
            return      # "I'm so nervous, I have a viva tomorrow": the viva will be asked about there
    if note.get("ask") is not True or not line.endswith("?") or len(line) > 120 or not 0 < hours <= KEEP_HOURS:
        return
    conn = memory_engine._get_connection()
    try:
        _table(conn)
        # One thing at a time: the newest matters most
        conn.execute("DELETE FROM care_notes WHERE asked = 0")
        conn.execute("INSERT INTO care_notes (said, line, ask_at, created_at) VALUES (?, ?, ?, ?)",
                     (text[:400], line, ask_at.isoformat(), now.isoformat()))
        conn.commit()
    finally:
        conn.close()
    print(f"[Care] Will ask in {hours:g} h: {line}")


def ask_after(now: datetime = None) -> str:
    """What he meant to ask, if it is time. Each is asked once."""
    now = now or datetime.now()
    try:
        conn = memory_engine._get_connection()
        try:
            _table(conn)
            conn.execute("DELETE FROM care_notes WHERE created_at < ?", ((now - timedelta(hours=2 * KEEP_HOURS)).isoformat(),))
            row = conn.execute("SELECT id, line FROM care_notes WHERE asked = 0 AND ask_at <= ? AND ask_at > ? ORDER BY id DESC LIMIT 1",
                               (now.isoformat(), (now - timedelta(hours=KEEP_HOURS)).isoformat())).fetchone()
            if row:
                conn.execute("UPDATE care_notes SET asked = 1 WHERE id = ?", (row[0],))
            conn.commit()
        finally:
            conn.close()
        return row[1] if row else ""
    except Exception as e:
        print(f"[Care] {e}")
        return ""


def lately(now: datetime = None) -> str:
    """For his prompt: what they told him about themselves in the last two days."""
    now = now or datetime.now()
    try:
        conn = memory_engine._get_connection()
        try:
            _table(conn)
            rows = conn.execute("SELECT said, created_at FROM care_notes WHERE created_at > ? ORDER BY id DESC LIMIT 2",
                                ((now - timedelta(hours=KEEP_HOURS)).isoformat(),)).fetchall()
        finally:
            conn.close()
    except Exception:
        return ""
    if not rows:
        return ""
    return "\nLATELY THEY TOLD YOU (keep it in mind, mention it only where it fits):\n" + "\n".join(
        f'  - {datetime.fromisoformat(at).strftime("%A %H:%M")}: "{said[:160]}"' for said, at in rows)
