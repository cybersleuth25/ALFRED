"""
Directed Speech Recognition Engine for Alfred / JARVIS.
======================================================
Intelligently determines whether an incoming spoken utterance is directed at the AI
assistant or is side-talk (conversing with someone else in the room, on a phone call,
or muttering to themselves).

Key Signals Evaluated:
1. Lexical Invocations: Assistant names, vocatives, wake words ('alfred', 'jarvis', 'friday', 'suno alfred', etc.)
2. Imperatives & Queries: Commands directed to software ('play', 'open', 'what is', 'weather', 'chalao', 'batao', etc.)
3. Interpersonal Side-Talk Vocatives: Words addressed to other humans ('bro', 'bhai', 'yaar', 'mom', 'dad', 'guys', etc.)
4. Telephony & Interpersonal Dialogue Patterns: 'on a call', 'call you later', 'phone uthao', 'pass the', 'did she say', etc.)
5. Turn-Taking Context: Active confirmation prompts, awaiting user choice, or recent assistant turn.
6. Multi-Modal Vision Gaze: Head pose alignment check from security engine camera feed.
7. Safe Ignored Policy: Drops side chatter silently with zero annoying nudges.
"""

import re
import os
import time
import shared
import care_engine
import plans_engine

# ── Explicit Assistant Vocatives & Wake Identifiers ──
ASSISTANT_IDENTIFIERS = frozenset([
    'alfred', 'jarvis', 'friday', 'alford', 'elfred', 'alfie', 'tarvis',
    'suno alfred', 'suno jarvis', 'suno friday', 'hey alfred', 'hey jarvis',
    'hey friday', 'yo alfred', 'assistant', 'computer', 'aal-fred', 'jarwis'
])

# ── Interpersonal Vocatives (Strong Indicator of talking to another human) ──
SIDE_TALK_VOCATIVES = [
    r'\b(bro|dude|bhai|yaar|bhaiya|didi|mom|dad|mummy|papa|uncle|auntie|guys|man|babe|baby|brotha|amma|appa|sirji)\b',
    r'\b(listen bro|sun bhai|bhai sun|yaar sun|arey yaar|arre bhai)\b',
]

# ── Third-Party Dialogue & Telephony Patterns ──
SIDE_TALK_PATTERNS = [
    # Phone calls
    r'\b(call you (later|back)|on a call|phone (pe|par)|phone uthao|disconnect kar|voice nahi aa rahi|can you hear me)\b',
    r'\b(hello haan|haan bolo|haan bhai|accha theek hai rakho|phone rakho)\b',
    # Talking to someone in the room
    r'\b(did (you|he|she|they) (see|hear|tell|say|go|come|eat))\b',
    r'\b(she told|he told|they said|she said|he said|usne bola|unhone bola)\b',
    r'\b(pass (me )?(the|that)|give (me )?(the|that)|mere ko de|mujhe do|paani do|bottle do)\b',
    r'\b(kahan (hai|gaya|ja raha)|kya kar raha hai|kab aayega|chalo chalein|let\'s go guys)\b',
    r'\b(khana (kha liya|ready hai|laao)|gate (band|kholo)|door (open|close)|light band kar)\b',
    # Self-talk / programmer muttering
    r'\b(wait why is this|let me see|let\'s see|syntax error|undefined is not|null pointer|where was i)\b',
    r'\b(why did this happen|compiler error|stack trace|line \d+)\b',
]

# ── Direct Assistant Command Imperatives & Queries ──
ASSISTANT_COMMAND_PATTERNS = [
    # Queries & Requests
    r'^(what|who|where|when|why|how|which|tell me|explain|describe|calculate|summarize)\b',
    r'^(can you|could you|would you|please|i want to|help me)\b',
    # System & Media Imperatives
    r'^(play|open|launch|start|stop|pause|resume|skip|remind|set|search|show|switch|lock|mute|unmute)\b',
    # Hindi / Hinglish Action Verbs
    r'\b(chalao|bajao|sunao|karo|batao|dikhao|lagao|rok do|band karo|shuru karo|badlo)\b',
    r'\b(mera gaana|mere gaane|daily gaane|spotify|weather|briefing|routine|start work|open work|work mode)\b',
    r'^(i am going to|i\'m going to|time to|let\'s|let us)\s+(?:start\s+)?work\b',
]

# Follow-up conversational window in seconds (after Alfred finishes answering)
ATTENTIVE_WINDOW_SECONDS = float(os.getenv("ATTENTIVE_FOLLOWUP_TIMEOUT", "8.0"))

_RE_ASSISTANT_NAME = re.compile(r"\b(?:alfred|jarvis|alford|elfred|alfie|tarvis|jarwis|aal-fred)\b")
_RE_VOCATIVE_WORD = re.compile(
    r"(?:^|\b(?:hey|hi|ok|okay|yo|suno|hello)\s+)(?:friday|assistant|computer)\b"   # "friday, play..." / "hey computer"
    r"|,\s*(?:friday|assistant|computer)[.!?]?$")                                    # "what's next, friday?"
_RE_ASKS = re.compile(r"^(?:(?:and|so|ok|okay|also|then|but)\s+)?(?:any|is|are|was|were|do|does|did|will|have|has|should|may|shall|kya|kaun|kab|kahan|kaise|kitna)\b")
_RE_FRIDAY_THE_DAY = re.compile(r"\b(?:on|this|next|last|every|by|till|until|before|after|is|it's|its)\s+friday\b")


_RE_PAL = re.compile(r"\b(?:man|bro|dude|yaar|bhai)\b")


def _is_work_for_him(text: str) -> bool:
    """"Add a robot to play when I am alone", with the game open; and anything he has to be told twice."""
    if re.match(r"^(?:no |but |alfred )?i (?:said|told you|asked you)\b", text.strip(), re.IGNORECASE):
        return True
    try:
        from tools import coding_jobs
        return coding_jobs.understand(text) is not None
    except Exception:
        return False


def names_assistant(lower: str) -> bool:
    """Is he being called by name? Whole words only, and "friday", "assistant" and "computer"
    count only when used to address him: "see you on friday" and "my computer is slow" are
    not calls for attention."""
    if _RE_ASSISTANT_NAME.search(lower):
        return True
    return bool(_RE_VOCATIVE_WORD.search(lower)) and not _RE_FRIDAY_THE_DAY.search(lower)


def sounds_like_side_talk(text: str) -> bool:
    """Words plainly meant for another person ("bro, ...", "call you back") and not naming the assistant."""
    lower = (text or "").lower()
    if names_assistant(lower):
        return False
    return any(re.search(p, lower) for p in SIDE_TALK_VOCATIVES + SIDE_TALK_PATTERNS)


def presence() -> tuple:
    """
    What the camera knows about who the words are for: (facing, others).

    facing  True: looking at the screen. False: head turned away. None: not in view, so unknown
            (a dark room or a covered camera must not make him deaf).
    others  people in the room besides the owner, as short descriptions.
    """
    facing = None
    if getattr(shared, "face_present", False):
        facing = bool(getattr(shared, "user_facing_camera", True))
    others = []
    try:
        import room_awareness
        others = room_awareness.others_present()
    except Exception:
        pass
    return facing, others


def presence_line(user_title: str = "the user") -> str:
    """One line for the model's context, so its own "is this for me?" judgement uses the room too."""
    facing, others = presence()
    if facing is None and not others:
        return ""
    bits = []
    if facing is True:
        bits.append(f"{user_title} is facing the screen")
    elif facing is False:
        bits.append(f"{user_title} has turned away from the screen")
    if others:
        bits.append("also in the room: " + ", ".join(others))
    line = "WHO THE WORDS ARE FOR: " + "; ".join(bits) + "."
    if others or facing is False:
        line += (" Speech that doesn't name you or clearly ask you for something is probably meant for "
                 "someone else: answer [IGNORE].")
    return "\n" + line


def is_speech_directed(text: str, context: dict = None) -> tuple[bool, str, float]:
    """
    Evaluates whether an utterance is directed at Alfred/JARVIS or is side-talk.
    
    Returns:
        (is_directed: bool, reason: str, confidence: float)
    """
    if not text or not text.strip():
        return False, "empty_speech", 0.0

    lower = text.lower().strip()
    words = lower.split()
    
    # ── SIGNAL 0: Acoustic Self-Echo Rejection ──
    # If the utterance matches what Alfred recently spoke through speakers, reject immediately!
    try:
        import voice_engine
        if voice_engine.is_self_echo(text):
            return False, "self_echo_from_speakers", 1.0
    except Exception:
        pass

    # ── SIGNAL 1: Explicit Assistant Name / Wake Invocation ──
    if names_assistant(lower):
        return True, "explicit_assistant_name", 1.0

    # ── SIGNAL 2: Active Dialogue State Context ──
    # If Alfred explicitly asked the user for confirmation or choice,
    # immediate replies like "yes", "sure", "no", "cancel", "friday" are 100% directed.
    if getattr(shared, 'awaiting_study_confirmation', False):
        if any(w in lower for w in ['yes', 'yeah', 'sure', 'do it', 'confirm', 'start', 'no', 'nope', 'cancel', 'haan', 'nahi']):
            return True, "dialogue_confirmation_answer", 0.98

    # ── Pre-compute side-talk regex matches (used by multiple signals below) ──
    has_side_voc = any(bool(re.search(pat, lower)) for pat in SIDE_TALK_VOCATIVES)
    has_side_pat = any(bool(re.search(pat, lower)) for pat in SIDE_TALK_PATTERNS)

    # Just called, or in the middle of talking with him and nobody else about: then "man" and "bro" are him
    if has_side_voc and getattr(shared, 'alfred_awake', False) and not any(re.search(pat, _RE_PAL.sub("", lower)) for pat in SIDE_TALK_VOCATIVES):
        facing, others = presence()
        try:
            import voice_engine
            since = time.time() - voice_engine.get_last_spoken_time()
        except Exception:
            since = 1e9
        if not others and facing is not False and (getattr(shared, 'awaiting_first_command', False) or since <= 20):
            has_side_voc = False

    # ── SIGNAL 2b: Active Conversation Mode ──
    # If Alfred is currently awake and awaiting user command in an active conversational turn,
    # and no human-addressed vocative or phone pattern is present, treat as directed!
    if getattr(shared, 'alfred_awake', False):
        if not has_side_voc and not has_side_pat:
            # Being awake is not enough: he may be dictating to another app, thinking aloud or on a
            # call, all while facing the screen. So it counts if it sounds like something you'd say
            # to an assistant, or it is a prompt reply to what the assistant just said.
            facing, others = presence()
            alone = not others and facing is not False
            if getattr(shared, 'awaiting_first_command', False):
                return True, "just_called", 0.9
            if any(re.search(pat, lower) for pat in ASSISTANT_COMMAND_PATTERNS):
                return True, "active_conversation_command", 0.88 if alone else 0.85
            try:
                import voice_engine
                since = time.time() - voice_engine.get_last_spoken_time()
            except Exception:
                since = 1e9
            if since <= (max(ATTENTIVE_WINDOW_SECONDS, 20.0) if alone else ATTENTIVE_WINDOW_SECONDS):
                # Alone, a reply can be a full sentence or a question; in company, only a short one.
                if len(words) <= (8 if alone else 6) or (alone and lower.endswith("?")):
                    return True, f"reply_to_assistant ({since:.1f}s)", 0.80 if alone else 0.75
            if alone and (lower.endswith("?") or _RE_ASKS.search(lower)):
                return True, "question_in_conversation", 0.80
            # "I said, won't you ask how I am?" and "I'm so tired" were dropped here as talk for somebody else
            if alone and _is_work_for_him(text):
                return True, "work_for_him", 0.85
            # He asked how the test went; the answer may well be a long one
            if alone and since <= 40 and plans_engine.awaiting_answer():
                return True, "answers_his_question", 0.85
            if alone and plans_engine.read(text):
                return True, "told_him_of_a_plan", 0.80
            if alone and care_engine.about_them(lower):
                return True, "told_him_how_they_are", 0.80
            if alone and since <= 45 and len(words) <= 12 and re.search(r"\b(?:you|your|you're)\b", lower):
                return True, "talking_to_him", 0.75
            if alone:
                return False, "not_addressed_to_assistant", 0.70
            why = "company_in_room" if others else "turned_away_from_screen"
            return False, f"{why}_not_addressed", 0.80

    # ── SIGNAL 3: Interpersonal Vocative Check (Talking to another human) ──
    if has_side_voc:
        # Check if the assistant's name was also used (e.g. "Bro alfred, play music")
        has_assistant_name = any(name in lower for name in ASSISTANT_IDENTIFIERS)
        if not has_assistant_name:
            return False, "interpersonal_vocative_detected", 0.95

    # ── SIGNAL 4: Telephony / Third-Party Conversational Pattern ──
    if has_side_pat:
        return False, "side_conversation_pattern_detected", 0.92

    # ── SIGNAL 5: Assistant Command / Query Imperatives ──
    for pat in ASSISTANT_COMMAND_PATTERNS:
        if re.search(pat, lower):
            return True, "assistant_command_imperative", 0.88

    # ── SIGNAL 6: Multi-Modal Head Pose & Visual Gaze Check ──
    try:
        user_facing = getattr(shared, 'user_facing_camera', True)
        if not user_facing:
            # User's head is turned sideways (>35 degrees) talking away from screen
            # Unless they used a direct imperative or wake word, treat as side-talk
            return False, "head_turned_away_from_screen", 0.85
    except Exception:
        pass

    # ── SIGNAL 7: Attentive Follow-up Window ──
    # If Alfred recently finished speaking (within ATTENTIVE_WINDOW_SECONDS),
    # short contextual utterances ("thank you", "next", "great", "ok", "got it")
    # are recognized as natural dialogue turn continuations.
    now = time.time()
    last_spoken = getattr(shared, 'last_assistant_speech_time', 0.0)
    time_since_speech = now - last_spoken

    if 0 < time_since_speech <= ATTENTIVE_WINDOW_SECONDS:
        if len(words) <= 5 and not has_side_voc and not has_side_pat:
            return True, f"attentive_turn_followup ({time_since_speech:.1f}s)", 0.75

    # ── SIGNAL 8: Fast Brain Verification for Ambiguous Sentences ──
    # If the sentence is longer than 4 words and ambiguous, check fast brain if enabled
    if len(words) >= 4 and os.getenv("ENABLE_BRAIN_DIRECTED_VERIFIER", "false").lower() == "true":
        try:
            directed_by_llm = _fast_brain_directed_check(text)
            if directed_by_llm is not None:
                return directed_by_llm, "fast_brain_classification", 0.85
        except Exception:
            pass

    # Default fail-safe: If not clearly directed, assume side-talk to prevent unwanted interruptions
    return False, "unrecognized_direction_safe_ignore", 0.65


def _fast_brain_directed_check(text: str) -> bool | None:
    """Uses the fast local/Groq model to classify ambiguous utterances (<200ms)."""
    client, model_name = shared.get_brain(smart=False)
    if not client:
        return None
    try:
        prompt = (
            f"Determine if this spoken sentence is DIRECTED TO an AI desktop assistant (asking for info, help, music, or command) "
            f"or SIDE_TALK (talking to another human, phone call, or self-muttering).\n"
            f"Utterance: \"{text}\"\n"
            f"Answer with ONLY ONE WORD: 'DIRECTED' or 'SIDE_TALK'."
        )
        res = client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=5,
            timeout=2.0
        )
        ans = res.choices[0].message.content.strip().upper()
        return "DIRECTED" in ans
    except Exception:
        return None
