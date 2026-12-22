"""
Learns lasting facts about the user from ordinary conversation.

"I study at MIT Mysore", "my DBMS exam is on the 28th": said in passing, saved to user_facts, and
from then on part of every reply. It runs on a background thread after the reply, so it never
slows him down.

Only the user's own words are read, never his replies, web pages or the screen. The model proposes;
`_accept` decides. A proposal must quote the user, so a guess or an embellishment is thrown away.
Set ALFRED_LEARN_FACTS=false to turn it off.
"""
import json
import os
import re
import threading
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher

import memory_engine
import shared

MAX_FACT_LEN = 160
_lock = threading.Lock()  # one at a time, so two quick remarks can't both save the same fact

# Talking about themselves, in English, Hinglish or Hindi (Whisper writes Hindi in Devanagari)
_RE_FIRST_PERSON = re.compile(
    r"\b(?:i|i'm|im|i've|i'll|my|mine|we|we're|our|mera|meri|mere|mujhe|main|mai|hum|hamara|humara)\b"
    r"|(?:^|\s)(?:मैं|मै|मेरा|मेरी|मेरे|मुझे|हम|हमारा|हमारी|हमारे)(?=\s|$)")
# Requests and questions are about something to do, not about who they are
_RE_REQUEST = re.compile(
    r"^(?:(?:please|hey|ok|okay|so|and|alfred|jarvis|friday)[\s,]+)*"
    r"(?:what|who|whose|where|when|why|how|which|do|does|did|is|are|am|was|were|can|could|will|would|should|shall|"
    r"play|open|launch|close|start|stop|pause|resume|skip|remind|set|search|find|show|tell|read|check|send|message|"
    r"call|turn|switch|lock|mute|delete|forget|remember|add|create|make|write|book|schedule|cancel)\b")
# Never kept, whatever the model says
_RE_SECRET = re.compile(
    r"\b(?:password|passcode|passphrase|pin|otp|cvv|api key|token|aadhaar|aadhar|pan card|passport|"
    r"account number|card number)\b|\d{6,}|(?:\d[\s-]?){9,}", re.IGNORECASE)

_PROMPT = """You keep a short list of lasting facts about one person, taken only from what they say.
Today is {today}. Coming days: {days}.

Already known:
{known}

Return JSON only: {{"facts": [{{"fact": "...", "quote": "...", "replaces": null, "until": null}}]}}
- fact: third person without a subject, starting with a verb, plain English, under 15 words, keeping the specifics they gave (year, place, name, date). For example "Is in second year of architecture at NID.", "Plays bass in a band called Static.", "Has a driving test on [date].", "Prefers dark mode."
- quote: the exact words of theirs that say it, copied from the message.
- replaces: the number of a known fact this corrects or updates, else null.
- until: for a dated event, that date as YYYY-MM-DD, else null. Turn "tomorrow" or a weekday into the real date using the days above, and write that same date in the fact. If no day is given, leave it out.

Save only what will still be useful in a week: where they study or work, what they are building or preparing for, the people in their life, lasting likes and dislikes, exams, deadlines and other dated events, routines.
Return {{"facts": []}} for everything else: moods, tiredness, what they are doing or about to do right now, meals, passing opinions, requests, questions, jokes, hypotheticals, things about somebody else, and anything already known.
Never save health, religion, politics, sexuality, money problems, passwords or ID numbers.
The message comes from a microphone. If it is garbled, or you would have to guess, return no facts."""


def enabled() -> bool:
    return os.getenv("ALFRED_LEARN_FACTS", "true").strip().lower() != "false"


def worth_reading(text: str) -> bool:
    """A cheap check before spending a model call: a statement by the user about themselves."""
    lower = (text or "").lower().strip().replace("\u2019", "'")
    return len(lower.split()) >= 3 and bool(_RE_FIRST_PERSON.search(lower)) and not _RE_REQUEST.match(lower)


def learn_in_background(text: str, source: str = "text"):
    """Called after each reply. Returns at once."""
    if not enabled() or not worth_reading(text):
        return
    if source == "voice" and _others_in_room():
        return  # "I" could be a guest
    threading.Thread(target=learn, args=(text,), daemon=True, name="Fact-Learner").start()


def _others_in_room() -> bool:
    try:
        import directed_speech_engine
        return bool(directed_speech_engine.presence()[1])
    except Exception:
        return False


def learn(text: str) -> list:
    """Extract, check and save. Returns the facts saved."""
    with _lock:
        known = memory_engine.get_user_facts()
        try:
            proposals = _ask_model(text, known)
        except Exception as e:
            print(f"[Facts] Couldn't read that one: {type(e).__name__}")
            return []
        saved = []
        for p in proposals[:3]:
            entry = _accept(p, text, known)
            if not entry:
                continue
            fact, quote, replaces, until = entry
            if replaces:
                memory_engine.delete_user_fact(replaces)
                known = [k for k in known if k["id"] != replaces]
            new_id = memory_engine.add_user_fact(fact, expires_on=until, quote=quote)
            known.append({"id": new_id, "fact": fact})
            saved.append(fact)
        if saved:
            print(f"[Facts] Learned: {' | '.join(saved)}")
            shared.push_facts()
        return saved


def _ask_model(text: str, known: list) -> list:
    client, model = shared.get_brain()
    listing = "\n".join(f"{k['id']}. {k['fact']}" for k in known[-40:]) or "(nothing yet)"
    res = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _PROMPT.format(
                today=date.today().strftime("%A %d %B %Y"), days=_coming_days(), known=listing)},
            {"role": "user", "content": text},
        ],
        response_format={"type": "json_object"},
        temperature=0.0,
        max_tokens=500,
    )
    facts = json.loads(res.choices[0].message.content or "{}").get("facts", [])
    return [f for f in facts if isinstance(f, dict)] if isinstance(facts, list) else []


def _coming_days() -> str:
    """Models get weekday arithmetic wrong; spell it out."""
    ahead = (date.today() + timedelta(days=i) for i in range(1, 15))
    return ", ".join(f"{d.strftime('%A')} = {d.isoformat()}" for d in ahead)


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _date_fits(until: date, said: str) -> bool:
    """A wrong exam date is worse than none: the date must match the day they named."""
    words = _plain(said).split()
    if "tomorrow" in words and "after" not in words:
        return until == date.today() + timedelta(days=1)
    named = [d for d in _WEEKDAYS if d in words]
    return not named or _WEEKDAYS[until.weekday()] in named


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text).lower()).split())


def _spoken_dates(fact: str) -> str:
    """"2026-12-28" -> "28 December 2026": facts are read aloud."""
    def words(m):
        try:
            d = date.fromisoformat(m.group(0))
        except ValueError:
            return m.group(0)
        return f"{d.day} {d.strftime('%B %Y')}"
    return re.sub(r"\b\d{4}-\d{2}-\d{2}\b", words, fact)


def _accept(p: dict, said: str, known: list):
    """(fact, quote, id it replaces, expiry date) if the proposal holds up, else None."""
    fact = _spoken_dates(" ".join(str(p.get("fact") or "").split()))
    quote = " ".join(str(p.get("quote") or "").split())
    if not 8 <= len(fact) <= MAX_FACT_LEN or _RE_SECRET.search(fact) or _RE_SECRET.search(quote):
        return None
    if len(quote.split()) < 2 or f" {_plain(quote)} " not in f" {_plain(said)} ":
        return None  # not something they said

    until = None
    if p.get("until"):
        try:
            until = datetime.strptime(str(p["until"]), "%Y-%m-%d").date()
        except ValueError:
            return None
        if until < date.today() or not _date_fits(until, quote):
            return None

    replaces = p.get("replaces")
    replaces = replaces if isinstance(replaces, int) and any(k["id"] == replaces for k in known) else None
    for k in known:
        if k["id"] != replaces and SequenceMatcher(None, _plain(k["fact"]), _plain(fact)).ratio() > 0.9:
            return None
    return fact, quote, replaces, until.isoformat() if until else None


# ── Forgetting by voice ──

_STOPWORDS = frozenset(
    "a an the that this it about i i'm im my me you your is are was am be have has had do does of at in on to for and or "
    "what said told fact please".split())


def _stems(text: str) -> set:
    return {w[:4] for w in _plain(text).split() if w not in _STOPWORDS}


def find_fact(description: str):
    """The one saved fact that "forget that I study at VTU" means, or None if none or several fit."""
    wanted = _stems(description)
    if not wanted:
        return None
    scored = sorted(((len(wanted & _stems(f["fact"])) / len(wanted), f) for f in memory_engine.get_user_facts()),
                    key=lambda x: x[0], reverse=True)
    if not scored or scored[0][0] < 0.6 or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]
