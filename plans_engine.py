"""
Plans: what they have on, and how it went.
==========================================

"I have a DBMS test tomorrow at ten." A butler would offer to put that in the calendar, would know about it
the next morning either way, and when it was over he would ask how it went and what they asked.

  * told     - a remark like that is understood here without a model, so he answers at once. He offers the
               calendar; whatever the answer, he remembers it.
  * calendar - what is in Google Calendar is looked at every quarter of an hour, by the proactive engine.
  * asking   - when something is over he asks about it, once. The things that matter (tests, interviews,
               matches, dates, and whatever they told him about themselves) he brings up by himself when they
               are at the desk; a meeting or an errand he mentions when he asks how the day was.
  * the day  - once an evening: "How was your day, sir?"

He keeps their answer with the plan, so "how did the last one go?" has one. Everything stays in the local
database and is deleted after two months. ALFRED_LEARN_FACTS=false turns off the remembering,
ALFRED_ASKS_AFTER=false the asking.
"""
import os
import random
import re
import threading
import time
from datetime import date, datetime, time as clock_time, timedelta

import memory_engine
import shared

KEEP_DAYS = 60
LOOK_EVERY = 900                # seconds between looks at the calendar
ANSWER_WITHIN = 240             # an answer to his question or offer comes within this, or it isn't one
STALE_AFTER = timedelta(hours=40)
_FMT = "%Y-%m-%dT%H:%M"

_lock = threading.RLock()


def enabled() -> bool:
    import fact_learner
    return fact_learner.enabled()


def _asks() -> bool:
    return os.getenv("ALFRED_ASKS_AFTER", "true").strip().lower() in ("1", "true", "yes", "on")


# ── What kind of thing it is ──

# kind: (words, how long it usually takes in minutes, does he bring it up by himself)
_KINDS = {
    "results": (r"results?|marks|scores", 60, True),
    "exam": (r"exams?|tests?|internals?|externals?|vivas?|quiz(?:zes)?|practicals?|semester|sem exams?|mid ?terms?|finals|paper|assessment|entrance|gate|(?-i:IA|CIE|SEE|MSE|ESE)(?:[- ]?\d)?", 150, True),
    "interview": (r"interviews?|placement|audition|selection round", 60, True),
    "show": (r"presentations?|seminar|demo|pitch|talk|speech|recital|performance|hackathon", 90, True),
    "match": (r"match(?:es)?|tournament|game|race|competition|contest|finals", 150, True),
    "date": (r"date", 180, True),
    "doctor": (r"doctor'?s?|dentist'?s?|hospital|surgery|operation|check-?up|scan|physio\w*|therapy|therapist", 60, True),
    "trip": (r"trip|flight|train|bus|journey|travel(?:ling)?|drive", 240, True),
    "party": (r"party|wedding|reception|function|engagement|ceremony|concert|movie|film|show|dinner|lunch|brunch|outing|fest|festival|reunion|get-?together", 180, True),
    "handing in": (r"submissions?|deadline|assignments?|homework|report due", 60, True),
    "meeting": (r"meetings?|call|appointment|stand-?up|sync|catch-?up|discussion|review|orientation|workshop|event|rehearsal|session", 60, False),
    "class": (r"class(?:es)?|lectures?|lab|labs|tuition|coaching|practice|gym|training|workout|shift|duty", 60, False),
}
_RE_KIND = {k: re.compile(rf"\b(?:{words})\b", re.IGNORECASE) for k, (words, _, _) in _KINDS.items()}
_RE_COMMON = re.compile(rf"^(?:{'|'.join(w for w, _, _ in _KINDS.values())}|with|and|of|the|for|at|to|a|an|my|in|on|final|first|second|third|internal|online|lab|team|project|class|work|college|school|mock|weekly|birthday)$", re.IGNORECASE)
# "Go to Omar", "Submit the report": something to do, not something that happens
_RE_TO_DO = re.compile(r"^(?!visit to\b|check-?(?:up|in)|get-|print-?out|study (?:group|session)|book (?:fair|club|launch)|help desk|(?-i:SEE)\b)(?:go|call|ring|buy|submit|hand in|turn in|pay|pick up|meet|visit|finish|complete|send|book|study|get|take|give|attend|write|prepare|"
                       r"drop|collect|return|renew|wash|clean|ask|talk to|speak to|apply|register|revise|present|see|check|bring|help|fix|order|print|sign)\b(?! (?:with|at|on)\b)", re.IGNORECASE)


def kind_of(what: str) -> str:
    if _RE_TO_DO.match(what) and not re.match(r"^(?:study|call|visit|book|check)$", what, re.IGNORECASE):
        return "to do"
    if _RE_KIND["doctor"].search(what):
        return "doctor"         # "doctor's appointment" is about the doctor
    # The word nearest the end is what it is: "project review meeting", "match practice"
    head = re.split(r"\b(?:with|for|at|on|of|in)\b", what, maxsplit=1)[0] or what
    found = [(m.end(), -i, k) for i, (k, rx) in enumerate(_RE_KIND.items()) for m in rx.finditer(head)]
    if not found:
        found = [(m.end(), -i, k) for i, (k, rx) in enumerate(_RE_KIND.items()) for m in rx.finditer(what)]
    return max(found)[2] if found else "other"


def _minutes(kind: str) -> int:
    return _KINDS[kind][1] if kind in _KINDS else 60


# ── When ──

_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_NUM = rf"(?:\d{{1,2}}|{'|'.join(_NUMBERS)})"
_MONTH = rf"(?:{'|'.join(_MONTHS)})[a-z]*"
_AMPM = r"(?:\s*(?P<ampm{0}>[ap]\.?\s?m\b\.?))"
_AT = r"(?:(?:at|by|from|around|about|exactly)\s+)"
_RE_CLOCK = re.compile(
    rf"\b(?:{_AT}?(?P<h1>{_NUM})(?:[:.](?P<m1>\d{{2}}))?{_AMPM.format(1)}"
    rf"|{_AT}(?P<rel>half past|quarter past|quarter to)\s+(?P<h2>{_NUM})\b{_AMPM.format(2)}?"
    rf"|{_AT}(?P<h3>{_NUM})(?:[:.](?P<m3>\d{{2}})|\s+(?P<w3>thirty|fifteen|forty[- ]five))?(?:\s*o'?\s?clock)?\b(?!\s*(?:%|percent|days?|weeks?|months?|marks|people|of us|places|{_MONTH}))"
    rf"|(?P<h4>\d{{1,2}}):(?P<m4>\d{{2}})\b"
    rf"|(?P<h5>{_NUM})\s*o'?\s?clock\b"
    rf"|{_AT}?(?P<noon>noon|midnight)\b)", re.IGNORECASE)
_RE_UNTIL = re.compile(rf"\s*(?:to|till|until|-|\u2013)\s*(?P<h>{_NUM})(?:[:.](?P<m>\d{{2}}))?(?:\s*(?P<ampm>[ap]\.?\s?m\b\.?))?(?!\w)", re.IGNORECASE)
_RE_PART = re.compile(r"\b(?:(?:in|on|this)\s+(?:the\s+)?)?(?P<part>morning|afternoon|evening|tonight|night)\b", re.IGNORECASE)
_RE_DAY = re.compile(
    rf"\b(?:(?P<two>(?:the\s+)?day after tomorrow|parson?)|(?P<one>tomorrow|tomorow|tmrw|kal)|(?P<zero>today|aaj|tonight|this (?:morning|afternoon|evening))"
    rf"|(?:(?:on|this|next|coming|the)\s+)*(?P<week>{'|'.join(_DAYS)})\b"
    rf"|in\s+(?P<n>{_NUM}|an?)\s+(?P<unit>minutes?|mins?|hours?|hrs?|days?|weeks?)"
    rf"|(?:on\s+)?(?:the\s+)?(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon1>{_MONTH})"
    rf"|(?:on\s+)?(?P<mon2>{_MONTH})\s+(?:the\s+)?(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?"
    rf"|(?:on\s+)?(?:the\s+)?(?P<d3>\d{{1,2}})(?:st|nd|rd|th))\b", re.IGNORECASE)


def _number(word) -> int:
    word = str(word).lower()
    return 1 if word in ("a", "an") else _NUMBERS.get(word) or int(word)


def _clock(hour: int, minute: int, ampm: str, part: str):
    if hour > 23 or minute > 59 or (ampm and hour > 12):
        return None
    ampm = (ampm or "").lower()[:1]
    if ampm == "p" or (not ampm and hour < 12 and part in ("afternoon", "evening", "tonight", "night")):
        hour = hour % 12 + 12
    elif ampm == "a":
        hour %= 12
    elif not part and 1 <= hour <= 6:
        hour += 12              # nobody's test is at three in the morning
    return clock_time(hour, minute)


def _read_clock(text: str, part: str):
    """(time, end time or None, where it stands in the text), or None."""
    for m in _RE_CLOCK.finditer(text):
        if m["noon"]:
            at = clock_time(12) if m["noon"].lower() == "noon" else clock_time(23, 59)
            return at, None, m.span()
        hour = _number(m["h1"] or m["h2"] or m["h3"] or m["h4"] or m["h5"])
        minute = int(m["m1"] or m["m3"] or m["m4"] or {"thirty": 30, "fifteen": 15}.get((m["w3"] or "").lower(), 45 if m["w3"] else 0))
        rel = (m["rel"] or "").lower()
        if rel:
            hour, minute = (hour, 30) if rel == "half past" else (hour, 15) if rel == "quarter past" else ((hour - 1) or 12, 45)
        ampm = m["ampm1"] or m["ampm2"]
        until = _RE_UNTIL.match(text, m.end())
        at = _clock(hour, minute, ampm or (until["ampm"] if until and _number(until["h"]) >= hour else None), part)
        if at is None:
            continue
        end = _clock(_number(until["h"]), int(until["m"] or 0), until["ampm"], part) if until else None
        if end and end <= at and end.hour < 12:
            end = end.replace(hour=end.hour + 12)
        return at, end if end and end > at else None, (m.start(), until.end() if until and end else m.end())
    return None


def _read_day(text: str, now: datetime):
    """(date or an exact moment, where it stands in the text), or None."""
    days = list(_RE_DAY.finditer(text))
    # "My 5th semester exam is tomorrow": a bare "5th" is a date only if nothing better is named
    for m in [m for m in days if not m["d3"]] + [m for m in days if m["d3"] and re.match(r"(?:on|the)\b", m[0], re.IGNORECASE)]:
        today = now.date()
        if m["two"]:
            return today + timedelta(days=2), m.span()
        if m["one"]:
            return today + timedelta(days=1), m.span()
        if m["zero"]:
            # "tonight" and "this evening" also say when: leave them for the part of the day
            return today, m.span() if m["zero"].lower() in ("today", "aaj") else (m.start(), m.start())
        if m["week"]:
            return today + timedelta(days=(_DAYS.index(m["week"].lower()) - today.weekday()) % 7 or 7), m.span()
        if m["n"]:
            n, unit = _number(m["n"]), m["unit"].lower()
            if unit.startswith("m"):
                return now + timedelta(minutes=n), m.span()
            if unit.startswith("h"):
                return now + timedelta(hours=n), m.span()
            return today + timedelta(days=n * (7 if unit.startswith("w") else 1)), m.span()
        day = int(m["d1"] or m["d2"] or m["d3"])
        month = m["mon1"] or m["mon2"]
        if month:
            # "I may 2" and "10 march past" aren't dates; the month's name must be one
            if not re.fullmatch(r"jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sept?(ember)?|oct(ober)?|nov(ember)?|dec(ember)?", month, re.IGNORECASE):
                continue
            tries = [(now.year + y, _MONTHS.index(month[:3].lower()) + 1) for y in (0, 1)]
        else:
            tries = [(now.year + (now.month + i - 1) // 12, (now.month + i - 1) % 12 + 1) for i in (0, 1, 2)]
        for y, mo in tries:
            try:
                found = date(y, mo, day)
            except ValueError:
                continue
            if found >= today:
                return found, m.span()
    return None


def _when(text: str, now: datetime):
    """{"start", "end", "timed", "part", "rest": the text without it}, or None if no day or time is named."""
    part_m = _RE_PART.search(text)
    part = part_m["part"].lower() if part_m else ""
    day = _read_day(text, now)
    # "at 5" must not be looked for inside "on the 5th"
    masked = text if not day else text[:day[1][0]] + "\0" * (day[1][1] - day[1][0]) + text[day[1][1]:]
    at = _read_clock(masked, part)
    if not day and not at:
        return None if not part_m or part_m["part"].lower() != "tonight" else _pack(now, now.date(), None, None, part, text, [part_m.span()])
    spans = [s for s in (day and day[1], at and at[2], part_m and part_m.span()) if s]
    if day and isinstance(day[0], datetime):
        return _pack(now, day[0].date(), day[0].time().replace(second=0, microsecond=0), None, part, text, spans)
    on = day[0] if day else now.date()
    if at and on == now.date() and datetime.combine(on, at[0]) <= now:
        later = datetime.combine(on, at[0]) + timedelta(hours=12)
        if later.date() == on and later > now and not re.search(r"\b[ap]\.?\s?m\b", text[at[2][0]:at[2][1]], re.IGNORECASE):
            at = (later.time(), None, at[2])                # "at eight", said at three in the afternoon
        elif not day:
            on += timedelta(days=1)
    return _pack(now, on, at and at[0], at and at[1], part, text, spans)


def _pack(now, on, at, end, part, text, spans):
    rest = list(text)
    for a, b in spans:
        rest[a:b] = " " * (b - a)
    starts_in = {"morning": 9, "afternoon": 14, "evening": 18, "tonight": 20, "night": 20}
    start = datetime.combine(on, at or clock_time(starts_in.get(part, 9)))
    return {"start": start, "end": datetime.combine(on, end) if end else None, "timed": at is not None, "part": part,
            "rest": re.sub(r"\s+", " ", "".join(rest)).strip()}


# ── What ──

_RE_UNREAL = re.compile(
    r"\?|\b(?:if|whether|unless|imagine|suppose|don'?t have|do not have|doesn'?t|didn'?t|haven'?t|hadn'?t|have no|has no|there is no|no longer|not have|never|"
    r"yesterday|last (?:night|week|month|time|year|\w+day)|ago|had|used to|wish|cancel+ed|called off|do i|did i|have i|when is|what time)\b", re.IGNORECASE)
_RE_NOT_A_PLAN = re.compile(
    r"\b(?:headache|migraine|fever|cold|cough|pain|ache|idea|questions?|doubts?|feeling|problems?|issues?|bugs?|errors?|time|lots?|much|many|nothing|something|anything|everything|"
    r"stuff|things?|money|apps?|files?|folders?|laptop|phone|free|hungry|more|few|left|energy|choice|chance|hope|clue|mood|birthday|test (?:file|case|server|data|suite|run|script|message|user)s?|"
    r"unit tests?|college|school|office|holiday|leave|off|power|internet|headphones?|cup|minutes?|hours?|days?|seconds?)\b", re.IGNORECASE)
_DET = r"(?:(?:a|an|my|our|the|this|that|some|another|one|also|just|got|to attend|to give|to write|to take|to appear for|to go (?:to|for)) )*"
_LEADS = [re.compile(p, re.IGNORECASE) for p in (
    rf"\b(?:i|we) (?:(?:also|just|still|actually|then) )?(?:have|got|will have|am having|are having)(?: got)? (?!to (?!attend|give|write|take|appear|go (?:to|for) )){_DET}(?P<what>.+)",
    r"\bmy (?P<what>.+?) (?:is|are|starts?|begins?|got|was|has been|have been)(?: (?:now|only|moved|shifted|postponed|rescheduled|pushed|to|scheduled|coming(?: up)?|from|on|at))*\s*(?:$|[,.;!]| (?:and|but|so)\b)",
    rf"\bthere (?:is|are) {_DET}(?P<what>.+)",
    rf"^(?:(?:and|so|but|well) )*(?:it )?is (?:my|our|the) (?P<what>.+)",
    rf"\b(?:mera|meri|mere|hamara|mujhe) (?P<what>.+?) (?:hai|hain)\b",
    rf"\bi am (?:giving|writing|attending|taking|appearing for|going for|going to) (?:(?:a|an|my|our|the) )+(?P<what>.+)",
)]
_RE_MEETING = re.compile(r"\b(?:i am|we are) (?P<how>meeting(?: up)?|seeing|having (?:lunch|dinner|coffee) with|catching up with)(?: with)? (?P<who>(?:my |the |our )?[\w. ]+)", re.IGNORECASE)
_RE_GOING = re.compile(r"\b(?i:i am|we are) (?i:going|flying|travell?ing|leaving|driving|heading|off)(?: (?:back|home|out|up|down))? (?:to|for) (?P<where>[A-Z]\w+(?: [A-Z]\w+)?)")
_RE_HAVE_TO = re.compile(r"\b(?:i|we) (?:(?:also|just|still|really) )?(?:have|need|got) to (?P<do>(?:submit|hand in|turn in|meet|present|pick up|drop|visit|call|pay|see|collect|send|book|buy|go to|return|renew) .+)", re.IGNORECASE)
_RE_CUT = re.compile(r"(?:[,;!?\n]|(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bMrs)(?<!\bProf)\.(?:\s|$)|\s(?:and|but|so|because|since|cause|coz|which|that|then|while|after|before|if|when|though|although|hence|therefore|whose|where|i|we|it|he|she|they)\b).*", re.IGNORECASE | re.DOTALL)
_RE_LOOSE_END = re.compile(r"(?:\s+(?:on|at|in|from|for|by|to|of|the|this|is|are|till|until|around|about|coming|sir|alfred|jarvis|friday|man|bro|dude|yaar|too|also|as well|you know|right|only|now|scheduled|due|up|a|an|my|next|exactly))+$", re.IGNORECASE)
_RE_LOOSE_START = re.compile(r"^(?:(?:on|at|in|the|this|a|an|my|our|big|also|got|important|small|little|next|coming|upcoming|of|due|up|just|quick)\s+)+", re.IGNORECASE)
_RE_SPLIT = re.compile(r"\s*(?:,\s*(?:and\s+)?(?:then\s+)?|\band\s+(?:then\s+|also\s+)?|\bthen\s+)(?=(?:(?:i|we) (?:also )?(?:have|got)|an?|my|there is)\b)", re.IGNORECASE)


_RE_MOVED = re.compile(r"\b(?:moved|shifted|postponed|preponed|rescheduled|pushed|instead|actually|not \w+day)\b", re.IGNORECASE)


def _plainly(text: str) -> str:
    text = " ".join((text or "").replace("\u2019", "'").split())
    text = re.sub(r"^(?:(?:hey|hi|ok|okay|so)[\s,]+)*(?:(?:alfred|jarvis)\b|friday(?=,))[\s,.]*", "", text, flags=re.IGNORECASE)
    for short, full in ((r"\b(i|we|they|you)'ve\b", r"\1 have"), (r"\bi'm\b", "I am"), (r"\bwe're\b", "we are"), (r"\b(there|it|that|tomorrow|today|tonight)'s\b(?! (?:schedule|weather|news))", r"\1 is"),
                        (r"\bgotta\b", "have to"), (r"\bi'll have\b", "I have")):
        text = re.sub(short, full, text, flags=re.IGNORECASE)
    return text


def read(text: str, now: datetime = None) -> list:
    """The plans they are telling him about: [{"what", "kind", "start", "end", "timed", "part"}]. Usually none."""
    now = now or datetime.now()
    text = _plainly(text)
    if len(text.split()) > 60:
        return []
    # "I have a test tomorrow. Can you quiz me?": only what is told, not what is asked
    told = [s for s in re.split(r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bProf\.)(?<=[.?!])\s+|,\s*(?:so |and |but )?(?=(?:can|could|will|would|what|how|should|please)\b)", text) if s and not _RE_UNREAL.search(s)]
    pieces, last_day, lead = [p for s in told for p in _RE_SPLIT.split(s) if p], None, False
    moved = bool(_RE_MOVED.search(text))
    found = []
    for piece in pieces:
        # "a DBMS test tomorrow and a viva on Friday": the second half leans on the first
        if lead and not re.search(r"\b(?:i|we|my|there|mera|meri)\b", piece, re.IGNORECASE):
            piece = "I have " + piece
        plan = _read_one(piece, now, last_day)
        if plan:
            lead, last_day = True, plan["start"].date()
            found.append({**plan, "moved": moved})
    return found[:4]


def _read_one(text: str, now: datetime, same_day=None):
    when = _when(text, now)
    if when is None or when["start"].date() > now.date() + timedelta(days=370):
        return None
    if same_day and not _read_day(text, now):
        when["start"] = datetime.combine(same_day, when["start"].time())
    if when["timed"] and when["start"] < now - timedelta(minutes=5):
        return None
    rest, what, kind = when["rest"], "", ""
    going, meeting, have_to = _RE_GOING.search(rest), _RE_MEETING.search(rest), _RE_HAVE_TO.search(rest)
    if meeting:
        kind = "date" if re.search(r"\b(?:girlfriend|boyfriend|wife|husband|fianc\w+)\b", meeting["who"], re.IGNORECASE) else "meeting"
        what = f"{kind} with " + _tidy(meeting["who"], keep_my=True)
    elif going:
        what, kind = f"trip to {going['where']}", "trip"
    elif have_to:
        what, kind = _tidy(have_to["do"]), "to do"
    else:
        for lead in _LEADS:
            m = lead.search(rest)
            what = _tidy(m["what"]) if m else ""
            if what:
                break
        kind = kind_of(what) if what else ""
    words = len(what.split())
    if not what or words > 8 or not re.search(r"[A-Za-z]{2}", what) or _RE_NOT_A_PLAN.search(what):
        return None
    if kind == "other" and (words > 5 or not (when["timed"] or when["part"] or when["start"].date() > now.date())):
        return None             # "I have college today" is not news
    return {"what": what, "kind": kind, **{k: when[k] for k in ("start", "end", "timed", "part")}}


def _tidy(what: str, keep_my: bool = False) -> str:
    what = _RE_CUT.sub("", " " + what, count=1).strip(" .,'\"-")
    what = _RE_LOOSE_END.sub("", " " + what).strip()
    return what if keep_my else _RE_LOOSE_START.sub("", what + " ").strip()


# ── Saying it ──

def inline(what: str) -> str:
    """As it stands in a sentence: "Team Meeting with Rahul" -> "team meeting with Rahul"."""
    return " ".join(w.lower() if _RE_COMMON.match(w) and not (w.isupper() and len(w) < 5) else w for w in what.strip().split())


def title(what: str) -> str:
    return what[:1].upper() + what[1:]


_RE_HAS_ITS_OWN = re.compile(r"^(?:(?:my|your|the|our|his|her|their)\b|\w+'s\b)", re.IGNORECASE)      # "Rahul's wedding" needs no "the"


def yours(plan) -> str:
    what = re.sub(r"\bmy\b", "your", inline(plan["what"]), flags=re.IGNORECASE)
    return what if _RE_HAS_ITS_OWN.match(what) and not re.match(r"(?:doctor|dentist)'s\b", what, re.IGNORECASE) else f"your {_visit(what, plan['kind'])}"


def have(what: str, at: str = "") -> str:
    """"You have your DBMS test at 10 o'clock", "You wanted to go to Omar today"."""
    kind = kind_of(what)
    plan = {"what": what, "kind": kind}
    if kind == "to do":
        said = _named(plan)
        return f"You wanted to {said[:1].lower() + said[1:]} {at}"
    return f"You have {yours(plan) if kind != 'other' else inline(what)} {at}"


def _visit(what: str, kind: str) -> str:
    return f"visit to the {what}" if kind == "doctor" and re.fullmatch(r"doctor|dentist|hospital|physio\w*|therapist", what, re.IGNORECASE) else what


def _clock_words(at: datetime) -> str:
    hour = at.strftime("%I").lstrip("0")
    if at.strftime("%H:%M") in ("12:00", "00:00"):
        return "noon" if at.hour else "midnight"
    return f"{hour}{at.strftime(':%M') if at.minute else ''} {'in the morning' if at.hour < 12 else 'in the afternoon' if at.hour < 17 else 'in the evening' if at.hour < 21 else 'at night'}"


def _day_words(on: date, now: datetime) -> str:
    ahead = (on - now.date()).days
    return "today" if ahead == 0 else "tomorrow" if ahead == 1 else f"on {on.strftime('%A')}" if ahead < 7 else f"on {on.day} {on.strftime('%B')}"


def when_words(plan, now: datetime = None) -> str:
    now = now or datetime.now()
    day = _day_words(plan["start"].date(), now)
    if not plan["timed"]:
        part = plan.get("part") or ""
        if not part:
            return day
        if day == "today":
            return "tonight" if part in ("tonight", "night") else f"this {part}"
        return f"{day} {'night' if part == 'tonight' else part}"
    at = _clock_words(plan["start"])
    if day == "today":
        at = at.replace("in the morning", "this morning").replace("in the afternoon", "this afternoon").replace("in the evening", "this evening").replace("at night", "tonight")
        return f"at {at}"
    return f"{day} at {at}"


# ── What he remembers ──

def _connect():
    conn = memory_engine._get_connection()
    conn.execute("""CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, what TEXT, kind TEXT, starts TEXT, ends TEXT, timed INTEGER, part TEXT,
                    source TEXT, event_id TEXT, state TEXT DEFAULT '', asked_at TEXT, outcome TEXT, created_at TEXT)""")
    return conn


_COLUMNS = "id, what, kind, starts, ends, timed, part, source, event_id, state, asked_at, outcome"


def _rows(where: str = "1", args=(), order: str = "starts") -> list:
    conn = _connect()
    try:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM plans WHERE {where} ORDER BY {order}", args).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        p = dict(zip(_COLUMNS.split(", "), r))
        p["start"], p["end"], p["timed"] = datetime.fromisoformat(p["starts"]), datetime.fromisoformat(p["ends"]), bool(p["timed"])
        out.append(p)
    return out


def _run(sql: str, args=()) -> int:
    conn = _connect()
    try:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _set(plan_id: int, **values):
    _run(f"UPDATE plans SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), plan_id))


def _over(plan) -> datetime:
    """When it will certainly be over."""
    if plan.get("end"):
        return plan["end"]
    if plan["timed"]:
        return plan["start"] + timedelta(minutes=_minutes(plan["kind"]))
    hour, minute = {"morning": (13, 0), "afternoon": (17, 0), "evening": (21, 0), "tonight": (22, 30), "night": (22, 30)}.get(plan.get("part") or "", (17, 0))
    return datetime.combine(plan["start"].date(), clock_time(hour, minute))


def _key(what: str) -> set:
    return {re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]+", what.lower())} - {"the", "my", "a", "an", "with", "to", "of", "for", "at", "in", "on", "and"}


def _alike(a: str, b: str) -> bool:
    """"WT test" and "Web Tech (WT) test", but not "WT test" and "DBMS test"."""
    one, other = _key(a), _key(b)
    return bool(one and other) and (one <= other or other <= one)


def remember(plan: dict, now: datetime = None) -> dict:
    """Saves one plan they told him about, or brings the one he knows up to date."""
    now = now or datetime.now()
    known = next((p for p in _rows("ends > ? AND (asked_at IS NULL OR asked_at = 'off')", (now.strftime(_FMT),)) if _alike(p["what"], plan["what"])
                  and (p["start"].date() == plan["start"].date() or (p["source"] == "told" and plan.get("moved")))), None)
    over = _over(plan)
    values = {"starts": plan["start"].strftime(_FMT), "ends": over.strftime(_FMT), "timed": int(plan["timed"]), "part": plan["part"]}
    if known and known["source"] == "calendar":
        return {**known, "known": True}         # the calendar knows best
    if known:
        if known["timed"] and not plan["timed"] and known["start"].date() == plan["start"].date():
            return {**known, "known": bool(known["event_id"])}
        moved = known["starts"] != values["starts"]
        _set(known["id"], **values, asked_at=None, **({"event_id": None} if moved else {}))
        return {**known, **plan, "end": over, "known": bool(known["event_id"]) and not moved, "event_id": None if moved else known["event_id"]}
    new_id = _run("INSERT INTO plans (what, kind, starts, ends, timed, part, source, created_at) VALUES (?, ?, ?, ?, ?, ?, 'told', ?)",
                  (plan["what"], plan["kind"], *values.values(), now.isoformat()))
    print(f"[Plans] Remembered: {plan['what']}, {when_words(plan, now)}")
    return {**plan, "id": new_id, "end": over, "source": "told", "event_id": None, "known": False}


# ── The calendar ──

_looked_at = 0.0


def look(now: datetime = None, force: bool = False) -> bool:
    """Compares notes with Google Calendar, now and then. Slow (network): from a background thread only."""
    global _looked_at
    if not force and time.time() - _looked_at < LOOK_EVERY:
        return False
    _looked_at = time.time()
    now = now or datetime.now()
    _run("DELETE FROM plans WHERE starts < ?", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
    from tools import calendar_tools
    _add_waiting(calendar_tools, now)
    since = datetime.combine(now.date() - timedelta(days=1), clock_time(0))
    until = since + timedelta(days=9)
    events = calendar_tools.events_between(since.astimezone(), until.astimezone())
    if events is None:
        return False
    with _lock:
        known = _rows("starts >= ? AND starts < ?", (since.isoformat(), until.isoformat()))
        here = set()
        for e in events:
            start, end = (e[k].astimezone().replace(tzinfo=None, second=0, microsecond=0) for k in ("start", "end"))
            what = e["summary"].strip()
            kind = "birthday" if e["birthday"] else kind_of(what)
            here.add(e["id"])
            mine = next((p for p in known if p["event_id"] == e["id"]), None) or next(
                (p for p in known if not p["event_id"] and p["start"].date() == start.date() and _alike(p["what"], what)), None)
            if e["all_day"]:
                end = datetime.combine(start.date(), clock_time(17))
            values = {"starts": start.strftime(_FMT), "ends": end.strftime(_FMT), "timed": int(not e["all_day"]), "event_id": e["id"]}
            if mine:
                if any(mine[k] != v for k, v in values.items()):
                    _set(mine["id"], **values)
            elif not e["recurring"] or kind == "birthday" or (kind in _KINDS and _KINDS[kind][2]):
                # The same class every Tuesday isn't something to ask about
                _run("INSERT INTO plans (what, kind, starts, ends, timed, part, source, event_id, created_at) VALUES (?, ?, ?, ?, ?, '', 'calendar', ?, ?)",
                     (what, kind, values["starts"], values["ends"], values["timed"], e["id"], now.isoformat()))
        for p in known:
            if p["event_id"] and p["event_id"] not in here and not p["asked_at"]:
                # Taken out of the calendar: then it isn't happening. What they told him themselves he still knows
                _run("DELETE FROM plans WHERE id = ?", (p["id"],))
    return True


def _add_waiting(calendar_tools, now: datetime):
    """They said yes while the calendar was out of reach."""
    for p in _rows("state = 'wanted' AND event_id IS NULL AND starts > ?", (now.isoformat(),)):
        try:
            _to_calendar(calendar_tools, p)
            print(f"[Plans] Now in the calendar: {p['what']}")
        except Exception as e:
            print(f"[Plans] {p['what']} still has to wait: {type(e).__name__}")
            return


def _to_calendar(calendar_tools, plan, before=None):
    timed = plan["timed"]
    remind = [before] if before else [60] if timed else [4 * 60]        # for a whole day: eight the evening before
    minutes = max(15, int((_over(plan) - plan["start"]).total_seconds() // 60)) if timed else 0
    event = calendar_tools.add_event(title(plan["what"]), plan["start"], minutes, not timed, remind)
    _set(plan["id"], event_id=event.get("id"), state="added")


# ── Being told: "Shall I put it in your calendar?" ──

_offer = None                   # {"plans", "at", "line"}
_offer_next = False             # his reply is still being written, and the offer comes after it

_OFFERS = ("Shall I put it in your calendar and remind you, {sir}?", "Would you like it in your calendar, {sir}, with a reminder?", "Shall I add it to your calendar, {sir}, and give you a nudge beforehand?")
_WISHES = {"exam": ("I'll be thinking of you.", "You'll manage it."), "interview": ("They'd be lucky to have you.",), "show": ("I'd like to have seen that.",),
           "match": ("Give them a proper game.",), "date": ("How very nice.",), "trip": ("Mind you pack the charger.",), "results": ("Fingers crossed.",)}


def _said(lines: tuple, sir: str, last=[""]) -> str:  # noqa: B006 - remembers the last one on purpose
    line = random.choice([x for x in lines if x != last[0]] or lines)
    last[0] = line
    return line.format(sir=sir)


def offer_line(plans: list, sir: str, now: datetime = None) -> str:
    """"Your DBMS test, tomorrow at 10 in the morning. Shall I put it in your calendar and remind you, sir?" """
    global _offer
    now = now or datetime.now()
    if len(plans) == 1:
        line = _said(_OFFERS, sir)
        if not plans[0]["timed"] and plans[0]["kind"] != "to do":
            line += " Tell me the time too, if you know it."
    else:
        line = f"Shall I put {'both' if len(plans) == 2 else 'all of them'} in your calendar, {sir}, with a reminder?"
    _offer = {"plans": plans, "at": time.time(), "line": line}
    return line


def acknowledge(plans: list, sir: str, now: datetime = None) -> str:
    """What he says on being told, offer included. No model: nobody should wait for this."""
    now = now or datetime.now()
    new = [p for p in plans if not p["known"]]
    if not new:
        p = plans[0]
        wish = _WISHES.get(p["kind"])
        return f"{title(_named(p))}, {when_words(p, now)}. It's in your calendar already, {sir}." + (f" {random.choice(wish)}" if wish else "")
    told = ", and ".join(f"{_named(p)} {when_words(p, now)}" for p in new)
    return f"{title(told)}. I'll remember. {offer_line(new, sir, now)}"


def _named(plan) -> str:
    return re.sub(r"\bmy\b", "your", inline(plan["what"]), flags=re.IGNORECASE) if plan["kind"] == "to do" else yours(plan)


_RE_YES = re.compile(r"^(?:(?:alfred|jarvis|oh|um|uh|hmm+|well|ok|okay|and)[\s,.]+)*(?:yes|yeah|yep|yup|ya|yaa?h|sure|haan?(?:ji)?|ji|please|of course|definitely|absolutely|go ahead|do it|do that|do so|add|put|ok|okay|why not|"
                     r"sounds good|that would be|that'd be|right|fine|alright|all right|you can|you may|you should|remind me|set (?:it|a reminder)|kar do|daal do|obviously|certainly|perfect|good idea)\b", re.IGNORECASE)
_RE_NO = re.compile(r"^(?:(?:alfred|jarvis|oh|um|uh|hmm+|well|ok|okay)[\s,.]+)*(?:no|nope|nah|nahi+n?|na|not now|not (?:necessary|needed|required|really)|don'?t|do not|leave it|skip|never ?mind|it'?s (?:fine|okay|ok|alright)|i'?ll (?:remember|do it|manage)|rehne do)\b", re.IGNORECASE)
_RE_BEFORE = re.compile(rf"\b(?P<n>{_NUM}|\d{{1,3}}|an?|half an)\s+(?P<unit>minutes?|mins?|hours?|hrs?|days?)\s+(?:before|earlier|prior|ahead|in advance)", re.IGNORECASE)
_RE_BARE_CLOCK = re.compile(rf"^(?:(?:yes|yeah|no|sure|ok|okay|it is|it's|its|at|around|from|the time is|time is|i think|think|make it|please|and|um|uh)[\s,.]+)*(?P<t>{_NUM}(?:[:. ](?:\d{{2}}|thirty|fifteen))?(?:\s*[ap]\.?\s?m\b\.?|\s*o'?\s?clock)?)(?:\s+(?:in the )?(?:morning|afternoon|evening|night|tomorrow|today|sir|please))*[.!]?$", re.IGNORECASE)


def pending_offer(last_said: str = None) -> bool:
    """Was that offer the last thing he said, a moment ago?"""
    return bool(_offer and time.time() - _offer["at"] < ANSWER_WITHIN and (last_said is None or _offer["line"] in last_said))


def answer(text: str, sir: str, now: datetime = None) -> str:
    """Their answer to the offer, carried out and put in words. "" if it wasn't an answer to that."""
    global _offer
    if not _offer:
        return ""
    now = now or datetime.now()
    plans, text = _offer["plans"], _plainly(text)
    before = _RE_BEFORE.search(text)
    rest = _RE_BEFORE.sub(" ", text)
    yes, no = _RE_YES.match(text), _RE_NO.match(text)
    at = None
    if len(plans) == 1 and len(rest.split()) <= 14:
        bare = _RE_BARE_CLOCK.match(rest)
        if bare and not re.search(r"\bat\b", rest, re.IGNORECASE):
            rest = re.sub(rf"\b{re.escape(bare['t'])}", f"at {bare['t']}", rest, count=1)
        named_day = _read_day(rest, now)
        if named_day and isinstance(named_day[0], datetime):
            when = _when(rest, now)
        else:
            on = named_day[0] if named_day else plans[0]["start"].date()
            clock = rest[:named_day[1][0]] + " " + rest[named_day[1][1]:] if named_day else rest
            # "At eleven" is eleven on that day, however late it is now
            when = _when(clock, max(now, datetime.combine(on, clock_time(0)))) or (named_day and _when(rest, now))
            if when:
                when["start"] = datetime.combine(on, when["start"].time())
        speaks_of_it = yes or no or bare or re.match(r"(?:it is|it'?s|its|at|on|from|around|make it|the time is)\b", rest, re.IGNORECASE)
        at = when if speaks_of_it and when and (when["timed"] or named_day) else None
    # "Yes yes, play something": that was for the music
    other = re.search(r"\b(?:play|open|close|search|volume|message|show|stop|pause|what|who|how|why)\b", rest, re.IGNORECASE)
    if not (yes or no or at) or other or len(text.split()) > 25:
        _offer = None
        return ""
    _offer = None
    if at:
        p = plans[0]
        clock = at["start"].time() if at["timed"] else p["start"].time()
        p.update(start=datetime.combine(at["start"].date(), clock), timed=at["timed"] or p["timed"], end=None, part=at["part"] or p.get("part") or "")
        p["end"] = _over(p)
        _set(p["id"], starts=p["start"].strftime(_FMT), ends=p["end"].strftime(_FMT), timed=int(p["timed"]))
        if no:                  # "No, it's at eleven"
            return f"{title(when_words(p, now))}, then. {offer_line(plans, sir, now)}"
    if no:
        return random.choice((f"Very well, {sir}. I'll remember it all the same.", f"As you like, {sir}. I'll keep it in mind myself.", f"No matter, {sir}. I've got it up here."))
    minutes = None
    if before:
        n = 0.5 if before["n"].lower().startswith("half") else _number(before["n"])
        minutes = int(n * {"m": 1, "h": 60, "d": 1440}[before["unit"][0].lower()])
    from tools import calendar_tools
    try:
        for p in plans:
            _to_calendar(calendar_tools, p, minutes)
    except Exception as e:
        print(f"[Plans] Couldn't add it: {type(e).__name__}: {e}")
        for p in plans:
            if not _rows("id = ? AND event_id IS NOT NULL", (p["id"],)):
                _set(p["id"], state="wanted")
        why = str(e) if isinstance(e, ConnectionError) else calendar_tools.why_not()
        if "signed me out" in why or "isn't connected" in why:
            return f"I've made a note of it, {sir}, but {why[:1].lower() + why[1:] if why.startswith('Your') else why} It goes in as soon as you have."
        return f"I can't reach Google just now, {sir}. I've made a note, and it goes in as soon as I can."
    p = plans[0]
    if len(plans) > 1:
        return f"Done, {sir}. {'Both are' if len(plans) == 2 else 'They are all'} in your calendar, each with a reminder."
    if minutes:
        nudge = f"a reminder {before.group(0).lower()}"
    else:
        nudge = "a reminder an hour before" if p["timed"] else "a reminder the evening before"
    return f"Done, {sir}. It's down for {re.sub(r'^(?:at|on) ', '', when_words(p, now))}, with {nudge}."


# ── Asking how it went ──

_ASK = {
    "exam": ("How did {it} go, {sir}? What did they ask?", "So, {sir}, how was {it}? Tell me all about it.", "How was {it}, {sir}? Kind, or cruel?", "That's {it} over with, {sir}. How did it go?"),
    "interview": ("How did {it} go, {sir}? What did they want to know?", "Well, {sir}? How was {it}?"),
    "show": ("How did {it} go, {sir}? Did they like it?", "So, {sir}, how was {it}? Tell me all about it."),
    "match": ("How was {it}, {sir}? Did you win?", "How did {it} go, {sir}? Do I congratulate you?"),
    "date": ("How was {it}, {sir}? If I may ask.", "Well, {sir}? How did {it} go?"),
    "doctor": ("How did {it} go, {sir}? What did they say?", "What did they tell you at {it}, {sir}?"),
    "trip": ("How was {it}, {sir}? Did you get there all right?", "How did {it} go, {sir}? Tell me about it."),
    "party": ("How was {it}, {sir}? Did you enjoy yourself?", "So, {sir}, how was {it}? Who was there?"),
    "handing in": ("Did {it} go in on time, {sir}?", "How did you get on with {it}, {sir}? All handed in?"),
    "results": ("How did {it} turn out, {sir}?", "Any news of {it}, {sir}? Were they kind to you?"),
    "to do": ("You meant to {it} {day}, {sir}. How did that go?", "Did you manage to {it}, {sir}?"),
    "other": ("How did {it} go, {sir}?", "How was {it}, {sir}? What happened?"),
}
_ASK_DAY = ("How was your day, {sir}?", "And how has your day been, {sir}?", "The day's nearly done, {sir}. How was it?", "Tell me about your day, {sir}. How did it go?", "How did today treat you, {sir}?")

_asked = None                   # {"ids", "at", "line", "about"}: he is waiting for the answer
_ready = {}                     # plan id -> the words he has chosen, so that they can be spoken to disk beforehand
_to_ask = None                  # (question, when): for the listening loop, which speaks it and then listens


def _question(plan, sir: str, now: datetime) -> str:
    kind = plan["kind"] if plan["kind"] in _ASK else "other"
    what = re.sub(r"\bmy\b", "your", _visit(inline(plan["what"]), plan["kind"]), flags=re.IGNORECASE)
    days = (now.date() - plan["start"].date()).days
    day = "today" if days <= 0 else "yesterday" if days == 1 else f"on {plan['start'].strftime('%A')}"
    if kind == "to do":
        it = what[:1].lower() + what[1:]
    elif _RE_HAS_ITS_OWN.match(what) and kind != "doctor":
        it = what
    else:
        it = ("yesterday's " if days == 1 else "your " if kind in ("date", "doctor", "trip", "results") else "the ") + what
    return random.choice(_ASK[kind]).format(it=it, day=day, sir=sir)


def _matters(plan) -> bool:
    """Worth bringing up by himself: they told him about it, or it is the kind of thing one is asked about."""
    return plan["source"] == "told" or plan["kind"] == "to do" or (plan["kind"] in _KINDS and _KINDS[plan["kind"]][2])


def due(now: datetime = None) -> list:
    """What is over and hasn't been asked about, the latest first."""
    now = now or datetime.now()
    try:
        rows = _rows("asked_at IS NULL AND outcome IS NULL AND kind != 'birthday' AND ends <= ? AND ends > ?",
                     ((now - timedelta(minutes=15)).strftime(_FMT), (now - STALE_AFTER).strftime(_FMT)), order="ends DESC")
    except Exception as e:
        print(f"[Plans] {e}")
        return []
    return rows


def question(sir: str, now: datetime = None, called: bool = False) -> dict:
    """What he would like to ask now: {"ids", "line", "about"}, or None. called: they called him, so it is a good moment."""
    if not _asks() or not enabled():
        return None
    now = now or datetime.now()
    waiting = due(now)
    matters = [p for p in waiting if _matters(p)]
    if matters:
        p = matters[0]
        line = _ready.get((p["id"], sir)) or _ready.setdefault((p["id"], sir), _question(p, sir, now))
        return {"ids": [p["id"]], "line": line, "about": inline(p["what"])}
    evening = (18 if called else 19) <= now.hour < 23
    if not evening or asked_about_day(now):
        return None
    small = [p for p in waiting if p["start"].date() == now.date() and (p["timed"] or p["kind"] != "other")][:1]
    key = (f"day {now.date()} {[p['id'] for p in small]}", sir)
    if key not in _ready:
        line = _said(_ASK_DAY, sir)
        if small:
            p = small[0]
            line += f" You had {yours(p)}{' at ' + _clock_words(p['start']).split(' in ')[0].split(' at ')[0] if p['timed'] else ''}."
        _ready[key] = line
    return {"ids": [p["id"] for p in small], "line": _ready[key], "about": "their day"}


def asked(q: dict, now: datetime = None):
    """He has just asked it."""
    global _asked
    now = now or datetime.now()
    for i in q["ids"]:
        _set(i, asked_at=now.isoformat())
        for key in [k for k in _ready if k[0] == i]:
            _ready.pop(key)
    if q["about"] == "their day" or now.hour >= 17:
        # "How did the test go?" at six is question enough for one evening
        day_asked(now)
    _asked = {**q, "at": time.time(), "answers": 0}


def day_asked(now: datetime = None):
    now = now or datetime.now()
    if not asked_about_day(now):
        _run("INSERT INTO plans (what, kind, starts, ends, timed, part, source, asked_at, created_at) VALUES ('day', 'day', ?, ?, 0, '', 'day', ?, ?)",
             (now.strftime(_FMT), now.strftime(_FMT), now.isoformat(), now.isoformat()))


def asked_about_day(now: datetime = None) -> bool:
    now = now or datetime.now()
    return bool(_rows("kind = 'day' AND starts >= ?", (now.date().isoformat(),)))


def speak_up(q: dict):
    """Ask it aloud without being called. The listening loop says it, so that it hears the answer."""
    global _to_ask
    _to_ask = (q, time.time())
    shared.force_wake = True


def take_question() -> dict:
    """For the listening loop: what woke him, if it was his own question."""
    global _to_ask
    taken, _to_ask = _to_ask, None
    return taken[0] if taken and time.time() - taken[1] < 20 else None


def awaiting_answer(last_said: str = None) -> bool:
    return bool(_asked and _asked["answers"] < 3 and time.time() - _asked["at"] < ANSWER_WITHIN and (last_said is None or _asked["line"] in last_said))


def heard(text: str) -> bool:
    """What they said next: kept with the plan, so that he knows it next week."""
    if not awaiting_answer() or not (text or "").strip():
        return False
    _asked["at"] = time.time()
    _asked["answers"] += 1
    ids = _asked["ids"] or [p["id"] for p in _rows("kind = 'day' AND starts >= ?", (datetime.now().date().isoformat(),))]
    for p in _rows(f"id IN ({','.join('?' * len(ids))})", ids):
        _set(p["id"], outcome=" / ".join(x for x in (p["outcome"], text.strip()) if x)[:500])
    return True


# ── Told in passing ──

_RE_RESULT = re.compile(r"\b(?:went|was|were|is over|are over|is done|finished|done with|over now|messed up|screwed up|aced|nailed|passed|failed|cracked|cleared|won(?!')|lost|flunked|wrote|gave|submitted|enjoyed|had)\b", re.IGNORECASE)
_RE_OFF = re.compile(r"\b(?:cancel+ed|called off|postponed|rescheduled|got moved|been moved|not happening|isn'?t happening|won'?t be happening|pushed (?:back|to)|shifted|forget (?:about )?(?:the|my|that)|don'?t have (?:the|my|a|any))\b", re.IGNORECASE)


def overhear(text: str, now: datetime = None):
    """"The WT test went well" before he could ask, or "the viva is cancelled": then he needn't ask any more."""
    text = _plainly(text)
    over, off = _RE_RESULT.search(text), _RE_OFF.search(text)
    if not (over or off) or "?" in text or not enabled():
        return
    now = now or datetime.now()
    said, kinds = _key(text), {k for k, rx in _RE_KIND.items() if rx.search(text)}

    def meant(p):
        words = _key(p["what"])
        generic = {w for w in words if any(rx.fullmatch(w) for rx in _RE_KIND.values())}
        # "the test" will do if there is one test; "the DBMS test" must not close the WT one
        named = said & (words - generic)
        return p["kind"] in kinds and (named or not (words - generic) or not _others(text)) or (words and words <= said)

    try:
        if off:
            for p in _rows("ends > ? AND asked_at IS NULL", (now.strftime(_FMT),)):
                if meant(p):
                    print(f"[Plans] Off: {p['what']}")
                    _set(p["id"], asked_at="off")
                    return
        elif over:
            for p in _rows("starts <= ? AND ends > ? AND asked_at IS NULL", (now.strftime(_FMT), (now - STALE_AFTER).strftime(_FMT)), order="starts DESC"):
                if meant(p):
                    _set(p["id"], asked_at=now.isoformat(), outcome=text[:500])
                    return
    except Exception as e:
        print(f"[Plans] {e}")


def _others(text: str) -> list:
    """Names like "DBMS" in front of "test": which one is meant."""
    return re.findall(r"\b[A-Z][A-Z0-9]+\b(?= \w)", text)


# ── For the rest of him ──

def coming(now: datetime = None, hours: float = 36, unwritten: bool = False) -> list:
    """What is ahead, soonest first. unwritten: only what isn't in the calendar."""
    now = now or datetime.now()
    try:
        return [p for p in _rows("ends > ? AND starts < ? AND kind NOT IN ('day') AND asked_at IS NULL", (now.strftime(_FMT), (now + timedelta(hours=hours)).strftime(_FMT)))
                if not (unwritten and p["event_id"])]
    except Exception as e:
        print(f"[Plans] {e}")
        return []


def also_between(start: datetime, end: datetime) -> str:
    """For "what do I have tomorrow?": what they told him and the calendar doesn't know. "" if nothing."""
    try:
        mine = [p for p in _rows("starts >= ? AND starts <= ? AND event_id IS NULL AND source = 'told' AND asked_at IS NULL", (start.strftime(_FMT), end.strftime(_FMT)))]
    except Exception:
        return ""
    if not mine:
        return ""
    return "Not in the calendar, but you told me: " + ", and ".join(f"{inline(p['what'])} {when_words(p)}" for p in mine) + "."


def about(line: str, plans: list) -> bool:
    """Is that line about one of these? Then somebody else needn't ask it as well."""
    said = _key(line)
    return any(_key(p["what"]) & said for p in plans)


def offering_next(yes: bool):
    global _offer_next
    _offer_next = yes


def for_prompt(now: datetime = None) -> str:
    """For the conversation: what they have on, how the last things went, and what he has just asked."""
    now = now or datetime.now()
    out = ""
    try:
        ahead = [p for p in coming(now, 48) if p["kind"] != "birthday"][:4]
        if ahead:
            out += "\nWHAT THEY HAVE ON (mention only where it fits):\n" + "\n".join(f"  - {inline(p['what'])}, {when_words(p, now)}" for p in ahead)
        gone = _rows("outcome IS NOT NULL AND starts > ?", ((now - timedelta(days=14)).isoformat(),), order="starts DESC")[:3]
        if gone:
            out += "\nHOW IT WENT, IN THEIR WORDS:\n" + "\n".join(f"  - {'their day' if p['kind'] == 'day' else inline(p['what'])}, {p['start'].strftime('%A %d %B')}: \"{p['outcome'][:160]}\"" for p in gone)
    except Exception as e:
        print(f"[Plans] {e}")
    if _asked and _asked["answers"] <= 3 and time.time() - _asked["at"] < ANSWER_WITHIN:
        out += (f"\nYOU HAVE JUST ASKED about {_asked['about']} (\"{_asked['line']}\"), and this is their answer. You want to hear what happened: react to the very thing they said, "
                "and if they said little, ask one easy question about it (what came up, what was hard, who was there). If they are done telling, let it rest.")
    if _offer_next:
        out += "\nThis time do NOT end with a question, and say nothing about calendars or reminders: a line about the calendar follows yours."
    return out
