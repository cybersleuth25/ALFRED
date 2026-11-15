"""
Startup Briefing Engine for Alfred.
====================================
Generates a concise, REAL intelligence briefing for Alfred to speak on first wake.

Includes:
- Time-of-day greeting
- Current weather for Chikkamagaluru (real data from wttr.in)
- Rain advisory ("Carry an umbrella if you head out")
- Pending task count
- Top news headline (1 only, for brevity)
- Battery status warning (if under 30%)

CRITICAL: Everything here is REAL data from live APIs. Nothing is fabricated.
If an API fails, that section is gracefully skipped.
"""

import os
import requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv

load_dotenv()

USER_CITY = os.getenv("USER_CITY", "Chikkamagaluru")


def _get_weather_wttr() -> dict:
    """
    Fetches structured weather data from wttr.in for the user's city.
    Returns a dict with: temp_c, feels_like, humidity, description, rain_chance, wind.
    Returns empty dict on failure.
    """
    try:
        url = f"https://wttr.in/{USER_CITY}?format=j1"
        resp = requests.get(url, timeout=8, headers={"User-Agent": "curl"})
        resp.raise_for_status()
        data = resp.json()

        current = data.get("current_condition", [{}])[0]
        # Get nearest weather forecast area for rain chance
        weather_today = data.get("weather", [{}])[0]
        hourly = weather_today.get("hourly", [])

        # Find the closest hourly forecast to current time
        current_hour = datetime.now().hour
        rain_chance = 0
        for h in hourly:
            h_time = int(h.get("time", "0")) // 100
            if h_time >= current_hour:
                rain_chance = int(h.get("chanceofrain", "0"))
                break

        return {
            "temp_c": current.get("temp_C", "?"),
            "feels_like": current.get("FeelsLikeC", "?"),
            "humidity": current.get("humidity", "?"),
            "description": current.get("weatherDesc", [{}])[0].get("value", "Unknown"),
            "rain_chance": rain_chance,
            "wind_kmph": current.get("windspeedKmph", "?"),
        }
    except Exception as e:
        print(f"[Briefing] Weather fetch failed: {e}")
        return {}


_WMO = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
        51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 61: "Light rain", 63: "Rain",
        65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow",
        75: "Heavy snow", 80: "Light showers", 81: "Showers", 82: "Heavy showers",
        95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail"}


def _get_weather_open_meteo() -> dict:
    """Fallback provider (no API key). Same dict shape as the wttr.in reader, or {} on failure."""
    try:
        geo = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                           params={"name": USER_CITY, "count": 1}, timeout=6).json()
        place = (geo.get("results") or [None])[0]
        if not place:
            return {}
        data = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={"latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                    "hourly": "precipitation_probability", "forecast_days": 1},
            timeout=8).json()
        cur = data.get("current", {})
        probs = data.get("hourly", {}).get("precipitation_probability", [])
        hour = datetime.now().hour
        rain = int(probs[hour]) if len(probs) > hour and probs[hour] is not None else 0
        return {
            "temp_c": round(cur.get("temperature_2m", 0)),
            "feels_like": round(cur.get("apparent_temperature", 0)),
            "humidity": cur.get("relative_humidity_2m", "?"),
            "description": _WMO.get(cur.get("weather_code"), "Unknown"),
            "rain_chance": rain,
            "wind_kmph": cur.get("wind_speed_10m", "?"),
        }
    except Exception as e:
        print(f"[Briefing] Open-Meteo fetch failed: {e}")
        return {}


def _get_weather_data() -> dict:
    """Weather for USER_CITY: wttr.in first, Open-Meteo if that fails. {} if both do."""
    return _get_weather_wttr() or _get_weather_open_meteo()


def _clean_headline(title: str) -> str:
    """Make a news-feed title speakable. Returns '' for ads/links/fragments.

    Google News titles look like 'Headline - Source'. Drop the source, site names/links and
    'live updates' style tails, and reject anything too short to be a real headline."""
    import re
    import html
    title = html.unescape(title or "").replace("<![CDATA[", "").replace("]]>", "").strip()
    title = re.sub(r"\s+[-–—|]\s+[^-–—|]{2,40}$", "", title)            # " - Euronews"
    title = re.sub(r"https?://\S+|\bwww\.\S+", "", title)
    title = re.sub(r"\b[\w-]+\.(?:com|org|net|in|co\.uk|co|io|tv)\b", "", title, flags=re.I)
    title = re.sub(r"[;:,]?\s*\b(?:live updates?|live blog|live|watch|photos?|video|maps?)\b[\w\s,]*$", "",
                   title, flags=re.I)
    title = re.sub(r"\s*\blive (?:updates?|blog)\s*:\s*", ": ", title, flags=re.I)  # "X Live Updates: Y" -> "X: Y"
    title = re.sub(r"\s+", " ", title).strip(" -–—|:;,")
    if len(title) < 25 or re.search(r"\b(sponsored|advertisement|promoted|subscribe)\b", title, re.I):
        return ""
    return title[:117] + "..." if len(title) > 120 else title


def _get_top_headline() -> str:
    """Fetches one clean top headline from Google News RSS. Returns empty string on failure."""
    try:
        import re
        url = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
        resp = requests.get(url, timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()

        for item in re.findall(r'<item>.*?</item>', resp.text, re.DOTALL)[:8]:
            m = re.search(r'<title>(.*?)</title>', item, re.DOTALL)
            clean = _clean_headline(m.group(1)) if m else ""
            if clean:
                return clean
        return ""
    except Exception as e:
        print(f"[Briefing] News fetch failed: {e}")
        return ""


def _get_battery_warning() -> str:
    """Returns a battery warning string if under 30% and not charging. Empty otherwise."""
    try:
        import psutil
        battery = psutil.sensors_battery()
        if battery and battery.percent <= 30 and not battery.power_plugged:
            return f"Your battery is at {battery.percent} percent and not charging. I'd recommend plugging in soon."
        return ""
    except Exception:
        return ""


def _get_pending_task_count() -> int:
    """Returns the number of pending tasks."""
    try:
        import memory_engine
        return len(memory_engine.get_pending_tasks())
    except Exception:
        return 0


def _get_task_summary(limit: int = 3) -> str:
    """Names the next pending tasks and flags overdue ones. Empty string if none/unavailable."""
    try:
        import memory_engine
        tasks = memory_engine.get_pending_tasks()
        if not tasks:
            return ""
        now = datetime.now().isoformat()
        overdue = [t for t in tasks if t.get("deadline") and str(t["deadline"]) < now]
        ordered = sorted(tasks, key=lambda t: (not t.get("deadline"), str(t.get("deadline") or "")))
        names = ", ".join(t["task"] for t in ordered[:limit])
        more = f" and {len(tasks) - limit} more" if len(tasks) > limit else ""
        line = f"{len(tasks)} pending task{'s' if len(tasks) != 1 else ''}: {names}{more}."
        if overdue:
            line += f" {len(overdue)} overdue."
        return line
    except Exception:
        return ""


def _load_cached_intel():
    """Return (weather, headline, cached_note) from the on-disk cache, or ({}, '', '')."""
    try:
        import json
        if not os.path.exists(BRIEFING_CACHE_PATH):
            return {}, "", ""
        with open(BRIEFING_CACHE_PATH, "r", encoding="utf-8") as f:
            cache = json.load(f)
        note = ""
        cached_at = cache.get("cached_at", "")
        if cached_at:
            cached_dt = datetime.fromisoformat(cached_at)
            secs = (datetime.now() - cached_dt).total_seconds()
            note = (f" (cached {int(secs // 3600)} hours ago)" if secs < 86400
                    else f" (cached on {cached_dt.strftime('%B %d')})")
        return cache.get("weather", {}), cache.get("headline", ""), note
    except Exception as e:
        print(f"[Briefing] Failed to load cached briefing: {e}")
        return {}, "", ""


def _display_name(sender: str) -> str:
    """'"Dr. Rao" <rao@uni.edu>' -> 'Dr. Rao'; a bare address stays as is."""
    import re
    name = re.sub(r"<[^>]*>", "", sender or "").strip(" \"'")
    return name or (sender or "someone")


def _get_mail_summary() -> str:
    """One line about unread mail (count + the first one the fast model thinks is important).
    Empty when mail isn't configured, the inbox is clear, or the server can't be reached."""
    try:
        from tools import email_tools
        if not email_tools.is_email_configured():
            return ""
        unread = email_tools.list_unread(max_count=10)
        if not unread:
            return ""
        n = len(unread)
        line = f"{n}{'+' if n >= 10 else ''} unread email{'s' if n != 1 else ''}."
        try:
            import proactive_engine
            important = [m for m, _ in proactive_engine._important_emails(unread)]
        except Exception:
            important = []
        if important:
            top = important[0]
            subject = (top.get("subject") or "").strip()[:80]
            line += (f" {len(important)} look{'s' if len(important) == 1 else ''} important; the first is from {_display_name(top['sender'])}"
                     f"{': ' + subject if subject else ''}.")
        return line
    except Exception as e:
        print(f"[Briefing] Mail summary failed: {e}")
        return ""


def _get_calendar_summary() -> str:
    """Fetches today's schedule from Google/Samsung Calendar if linked. Returns empty string otherwise."""
    try:
        from tools import calendar_tools
        return calendar_tools.get_today_events_summary()
    except Exception:
        return ""


BRIEFING_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Alfred_Workspace", "briefing_cache.json")

def _is_offline() -> bool:
    """Checks for active internet connectivity with a fast timeout."""
    import socket
    try:
        socket.setdefaulttimeout(1.5)
        # Check by connecting to a reliable public DNS IP address
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("8.8.8.8", 53))
        return False
    except Exception:
        return True

def generate_startup_briefing(user_name: str) -> str:
    """
    Generates a concise, REAL intelligence briefing for Alfred to speak on first wake.
    Uses the local LLM to phrase the raw data naturally and uniquely every time.
    """
    now = datetime.now()
    hour = now.hour

    # Time-of-day context
    if 5 <= hour < 12:
        time_context = "morning"
    elif 12 <= hour < 17:
        time_context = "afternoon"
    elif 17 <= hour < 22:
        time_context = "evening"
    else:
        time_context = "late night"

    weather = {}
    headline = ""
    cached_note = ""

    # Check connection. If offline, load cached data to avoid blocking timeouts.
    if _is_offline():
        print("[Briefing] System is offline. Loading cached intelligence...")
        try:
            import json
            if os.path.exists(BRIEFING_CACHE_PATH):
                with open(BRIEFING_CACHE_PATH, "r", encoding="utf-8") as f:
                    cache = json.load(f)
                    weather = cache.get("weather", {})
                    headline = cache.get("headline", "")
                    cached_at_str = cache.get("cached_at", "")
                    if cached_at_str:
                        cached_dt = datetime.fromisoformat(cached_at_str)
                        time_diff = datetime.now() - cached_dt
                        if time_diff.total_seconds() < 86400:
                            cached_note = f" (cached {int(time_diff.total_seconds() // 3600)} hours ago)"
                        else:
                            cached_note = f" (cached on {cached_dt.strftime('%B %d')})"
        except Exception as e:
            print(f"[Briefing] Failed to load cached briefing: {e}")
            
        task_count = _get_pending_task_count()
        batt_warning = _get_battery_warning()
        calendar_summary = ""
        mail_summary = ""
    else:
        # Gather Data in parallel (cuts ~15s sequential → ~5s parallel)
        with ThreadPoolExecutor(max_workers=6) as pool:
            weather_future = pool.submit(_get_weather_data)
            task_future = pool.submit(_get_pending_task_count)
            batt_future = pool.submit(_get_battery_warning)
            news_future = pool.submit(_get_top_headline)
            calendar_future = pool.submit(_get_calendar_summary)
            mail_future = pool.submit(_get_mail_summary)
            
            try:
                weather = weather_future.result(timeout=10)
            except Exception:
                weather = {}
            try:
                task_count = task_future.result(timeout=5)
            except Exception:
                task_count = 0
            try:
                batt_warning = batt_future.result(timeout=3)
            except Exception:
                batt_warning = ""
            try:
                headline = news_future.result(timeout=8)
            except Exception:
                headline = ""
            try:
                calendar_summary = calendar_future.result(timeout=5)
            except Exception:
                calendar_summary = ""
            try:
                mail_summary = mail_future.result(timeout=10)
            except Exception:
                mail_summary = ""

        # A live fetch failed while online (timeout, API down): fall back to the cache for that source
        if not weather or not headline:
            c_weather, c_headline, c_note = _load_cached_intel()
            if not weather and c_weather:
                weather, cached_note = c_weather, c_note
            if not headline and c_headline:
                headline = c_headline

        # Save successfully retrieved data to cache
        if (weather or headline) and not cached_note:
            try:
                import json
                os.makedirs(os.path.dirname(BRIEFING_CACHE_PATH), exist_ok=True)
                with open(BRIEFING_CACHE_PATH, "w", encoding="utf-8") as f:
                    json.dump({
                        "weather": weather,
                        "headline": headline,
                        "cached_at": datetime.now().isoformat()
                    }, f)
            except Exception as e:
                print(f"[Briefing] Failed to cache briefing data: {e}")

    return _compose_digest(
        user_name=user_name, time_context=time_context, weather=weather, cached_note=cached_note,
        task_count=task_count, calendar_summary=calendar_summary, batt_warning=batt_warning,
        headline=headline, mail_summary=mail_summary,
    )


# ============================================================
#  DIGEST COMPOSITION  (modelled on OpenJarvis' morning_digest)
# ============================================================
# Rules carried over: data is pre-collected and passed as a <collected_data> block,
# sections run in decreasing order of importance, only sources that returned data are
# mentioned, zero hallucination, <=200 words, honorific used sparingly, and no
# markdown/emoji/bullets/headers (the text is spoken aloud).

DIGEST_WORD_LIMIT = 200
MAX_HONORIFIC_USES = 3


def _yesterday_line() -> str:
    """One-line recap of yesterday from the end-of-day stats the evening debrief saves."""
    try:
        import datetime as _dt
        import digest_store
        day = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
        st = digest_store.get_daily_stats(day)
        if not st:
            return ""
        bits = []
        if st.get("focus_minutes"):
            bits.append(f"{st['focus_minutes']} focus minutes")
        if st.get("tasks_completed"):
            bits.append(f"{st['tasks_completed']} task{'s' if st['tasks_completed'] != 1 else ''} completed")
        if st.get("streak"):
            bits.append(f"a {st['streak']} day study streak")
        return ("Yesterday: " + ", ".join(bits) + ".") if bits else ""
    except Exception:
        return ""


def _collect_sections(time_context, weather, cached_note, task_count, calendar_summary,
                      batt_warning, headline, yesterday="", mail_summary="") -> list:
    """Return [(SECTION, text)] in decreasing order of importance. Empty sources are omitted."""
    sections = []
    if batt_warning:
        sections.append(("ALERTS", batt_warning))
    if mail_summary:
        sections.append(("MESSAGES", mail_summary.strip()))
    if calendar_summary:
        sections.append(("CALENDAR", calendar_summary.strip()))
    task_text = _get_task_summary() if task_count > 0 else ""
    if task_count > 0:
        sections.append(("TASKS", task_text or f"{task_count} pending task{'s' if task_count != 1 else ''}."))
    if yesterday:
        sections.append(("YESTERDAY", yesterday))
    if weather:
        temp = weather.get("temp_c", "?")
        desc = str(weather.get("description", "")).lower()
        rain = weather.get("rain_chance", 0)
        line = f"{temp} degrees Celsius, {desc} in {USER_CITY}{cached_note}."
        if rain >= 60:
            line += " High chance of rain."
        elif rain >= 30:
            line += " Moderate chance of rain."
        sections.append(("WEATHER", line))
    if headline:
        sections.append(("WORLD", headline))
    return sections


def _clean_for_speech(text: str) -> str:
    """Strip markdown headers, bullets, emphasis and emoji so the digest reads and speaks cleanly."""
    import re
    text = re.sub(r"(?m)^\s*(#{1,6}|[-*•]|\d+[.)])\s+", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"[*_]{1,2}([^*_\n]+)[*_]{1,2}", r"\1", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF☀-➿️]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _figures(text: str) -> set:
    """Every number in the text, without leading zeros ('07:05' -> {'7', '5'})."""
    import re
    return {n.lstrip("0") or "0" for n in re.findall(r"\d+", text or "")}


def _digest_problem(text: str, title: str, grounding: str = None):
    """Return a short reason the digest is unacceptable, or None.

    With `grounding` (the collected data plus the prompt that carries the date), any figure in
    the draft that appears nowhere in it is treated as invented: a temperature, a count or a
    time the model made up is the most damaging kind of mistake in a briefing."""
    import re
    if not text:
        return "empty output"
    if len(text.split()) > DIGEST_WORD_LIMIT:
        return f"over {DIGEST_WORD_LIMIT} words, shorten it"
    if len(re.findall(rf"(?<!\w){re.escape(title.lower())}(?!\w)", text.lower())) > MAX_HONORIFIC_USES:
        return f"use '{title}' no more than {MAX_HONORIFIC_USES} times"
    if grounding is not None:
        invented = sorted(_figures(text) - _figures(grounding))
        if invented:
            return f"these figures are not in the data, remove them: {', '.join(invented[:5])}"
    return None


def _fallback_digest(title: str, time_context: str, sections: list) -> str:
    """Deterministic digest used when the LLM is unavailable or fails the checks."""
    parts = [f"Good {time_context}, {title}."]
    parts += [text if text.endswith(".") else text + "." for _, text in sections]
    return " ".join(parts)


def run_digest(kind, system, user_msg, collected, title, sources, complete, fallback, model=""):
    """Draft -> rule checks -> model-judge score -> (one rewrite with feedback) -> store.

    `complete(messages) -> str` is the chat function. Returns the saved artifact; its `.text`
    is the digest to deliver. Never raises: judge failures are ignored, and if the model is
    down or both drafts fail the rule checks, `fallback()` builds a deterministic digest."""
    import digest_store
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_msg}]
    grounding = f"{system}\n{user_msg}\n{collected}"
    text, score, feedback, regenerated = "", None, "", False
    usable = []   # rule-clean drafts the judge scored low: (score, draft, feedback)
    for attempt in range(2):
        try:
            draft = _clean_for_speech(complete(messages))
        except Exception as e:
            print(f"[Digest] {kind} generation failed: {e}")
            draft = ""
        problem = _digest_problem(draft, title, grounding)
        d_score, d_feedback = (None, "")
        if not problem:
            d_score, d_feedback = digest_store.evaluate(draft, collected, complete)
            if d_score is not None and d_score < digest_store.SCORE_THRESHOLD:
                problem = f"quality score {d_score:.1f}/10: {d_feedback or 'improve accuracy and brevity'}"
                usable.append((d_score, draft, d_feedback))
        if not problem:
            text, score, feedback = draft, d_score, d_feedback
            break
        if attempt == 0:
            regenerated = True
            messages = messages + [{"role": "assistant", "content": draft or "(empty)"},
                                   {"role": "user", "content": f"Rewrite it: {problem}. Same rules."}]
    if not text and usable:
        # Neither draft satisfied the judge. Deliver the better rule-clean one (the rewrite on a
        # tie) rather than throwing away a sound first draft because the rewrite broke a rule.
        score, text, feedback = max(reversed(usable), key=lambda u: u[0])
    if not text:
        print(f"[Digest] {kind}: using deterministic fallback.")
        text, score, feedback = fallback(), None, "deterministic fallback"
    art = digest_store.DigestArtifact(kind=kind, text=text, sources=sources,
                                      model=model or getattr(complete, "model", ""),
                                      score=score, feedback=feedback, regenerated=regenerated)
    digest_store.save(art)
    return art


def _compose_digest(user_name, time_context, weather, cached_note, task_count,
                    calendar_summary, batt_warning, headline, mail_summary="") -> str:
    import persona_engine
    persona = persona_engine.get_active_persona()
    title = persona.get_title(user_name)

    sections = _collect_sections(time_context, weather, cached_note, task_count,
                                 calendar_summary, batt_warning, headline, _yesterday_line(), mail_summary)
    if not sections:
        return f"Good {time_context}, {title}. How may I assist you?"

    collected = "\n".join(f"[{name}] {text}" for name, text in sections)
    system = (
        f"{persona.personality_prompt}\n"
        f"Today is {datetime.now().strftime('%A, %d %B %Y')}, {datetime.now().strftime('%H:%M')}. "
        f"Address the user as '{title}'.\n"
        "You receive structured data from the user's connected services. The data has ALREADY "
        "been collected and appears in the user message inside <collected_data>.\n"
        "Produce a concise spoken briefing in decreasing order of importance. Open briefly with "
        "the honorific and end after the last supported item.\n"
        "Rules:\n"
        "- ONLY facts from the data. Zero hallucination.\n"
        "- NEVER mention disconnected or unavailable sources.\n"
        "- NEVER invent personal context or claim, offer, or suggest actions.\n"
        "- Acknowledge every source that returned data, even briefly.\n"
        "- No markdown, emojis, bullets, or headers.\n"
        f"- STRICT LIMIT: {DIGEST_WORD_LIMIT} words. Be concise.\n"
        f"- Use the honorific no more than {MAX_HONORIFIC_USES} times."
    )
    user_msg = f"Give the {time_context} briefing.\n<collected_data>\n{collected}\n</collected_data>"

    import llm_engine

    def complete(messages):
        res = llm_engine.chat(messages=messages, options={"temperature": 0.4, "num_predict": 320})
        complete.model = res.get("model") or getattr(complete, "model", "")
        return res["message"]["content"]

    art = run_digest(
        "morning", system, user_msg, collected, title, [n for n, _ in sections], complete,
        lambda: _fallback_digest(title, time_context, sections),
    )
    _LAST_DIGEST["morning"] = art
    return art.text


_LAST_DIGEST = {}      # kind -> most recent DigestArtifact (so callers can mark delivery channels)


# ============================================================
#  FIRST-WAKE BRIEFING, READY BEFORE IT IS ASKED FOR
# ============================================================
# Building the briefing means five network fetches and up to four model calls: 5-15 s of
# silence if it only starts when the wake word is heard. alfred.py builds it during boot
# instead (and pre-renders its audio), so the first "Alfred" is answered at once.

import threading as _threading

STARTUP_BRIEFING_MAX_AGE = 20 * 60     # older than this at wake time: rebuilt, the data has moved on
_startup_lock = _threading.Lock()
_startup_ready = None                  # (made_at, user_name, persona_name, text)


def startup_briefing(user_name: str) -> str:
    """The first-wake briefing: the one built at boot if it is still fresh and was written for
    the persona now on duty, otherwise a new one. A wake that arrives while the boot-time build
    is still running waits for it rather than starting a second."""
    global _startup_ready
    import time as _time
    import persona_engine
    with _startup_lock:
        persona = persona_engine.get_active_persona().name
        ready = _startup_ready
        if ready and ready[1:3] == (user_name, persona) and _time.time() - ready[0] < STARTUP_BRIEFING_MAX_AGE:
            return ready[3]
        text = generate_startup_briefing(user_name)
        _startup_ready = (_time.time(), user_name, persona, text)
        return text


def prefetch_startup_briefing(user_name: str) -> None:
    """Boot-time: build the briefing and synthesise its audio. Never raises."""
    if os.getenv("ALFRED_PREFETCH_BRIEFING", "true").strip().lower() not in ("1", "true", "yes", "on"):
        return
    try:
        text = startup_briefing(user_name)
        import voice_engine
        voice_engine.prepare(text)
        print("[Briefing] First-wake briefing is ready.")
    except Exception as e:
        print(f"[Briefing] Prefetch failed (it will be built on first wake instead): {e}")
