"""
Evening Executive Debrief Engine for JARVIS / ALFRED.
=====================================================
Synthesizes daily telemetry into a spoken executive summary and markdown dossier:
- Tasks completed vs pending from SQLite memory.
- Focus & study metrics (Protocol Omega dwell time, streak, distractions).
- Active applications and ScreenPipe window dwell intelligence.
- Security sentinel events (tripwires, acoustic alerts).
- Spoken in the voice and tone of the active persona (Alfred, Jarvis, Friday).
- Markdown debrief report written to Alfred_Workspace/debriefs/debrief_YYYY-MM-DD.md.
"""

import os
import datetime
import psutil
from dotenv import load_dotenv

import shared
import persona_engine
import memory_engine
import voice_engine
import briefing_engine
import digest_store

load_dotenv()

USER_NAME = os.getenv("ALFRED_USER_NAME", "User")
DEBRIEF_DIR = os.path.join(os.path.dirname(__file__), "Alfred_Workspace", "debriefs")
os.makedirs(DEBRIEF_DIR, exist_ok=True)


def _get_todays_tasks() -> dict:
    """Retrieves tasks completed today and tasks remaining pending."""
    conn = None
    try:
        conn = memory_engine._get_connection()
        cursor = conn.cursor()
        today_str = datetime.date.today().isoformat()
        
        # Completed tasks
        cursor.execute("SELECT task, added_at FROM tasks WHERE completed = 1 AND added_at LIKE ?", (f"{today_str}%",))
        completed = [row[0] for row in cursor.fetchall()]

        # Pending tasks
        cursor.execute("SELECT task, deadline FROM tasks WHERE completed = 0")
        pending = [{"task": row[0], "deadline": row[1]} for row in cursor.fetchall()]
        
        return {"completed": completed, "pending": pending}
    except Exception as e:
        print(f"[Debrief Engine] Task retrieval error: {e}")
        return {"completed": [], "pending": []}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _get_todays_security_incidents() -> list:
    """Retrieves security incidents logged today."""
    conn = None
    try:
        conn = memory_engine._get_connection()
        cursor = conn.cursor()
        today_str = datetime.date.today().isoformat()
        cursor.execute("""
            SELECT incident_type, severity, details, timestamp 
            FROM security_incidents 
            WHERE timestamp LIKE ? 
            ORDER BY id DESC LIMIT 10
        """, (f"{today_str}%",))
        rows = cursor.fetchall()
        return [{"type": r[0], "severity": r[1], "details": r[2], "time": r[3]} for r in rows]
    except Exception:
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _get_screenpipe_highlights() -> list:
    """Pulls recent screen memory observations logged today."""
    conn = None
    try:
        conn = memory_engine._get_connection()
        cursor = conn.cursor()
        today_str = datetime.date.today().isoformat()
        cursor.execute("""
            SELECT memory_text FROM semantic_memories 
            WHERE category = 'screen_memory' AND created_at LIKE ? 
            ORDER BY id DESC LIMIT 6
        """, (f"{today_str}%",))
        rows = cursor.fetchall()
        highlights = []
        for r in rows:
            text = r[0].replace("Screen content:", "").strip()
            if len(text) > 30:
                highlights.append(text[:120] + "...")
        return highlights
    except Exception:
        return []
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def _debrief_sections(tasks_info, incidents, focus_progress, focus_goal, focus_streak,
                      distractions, battery_pct, screen_notes) -> list:
    """[(SECTION, text)] in decreasing order of importance. Empty sources are omitted."""
    sections = []
    if incidents:
        sections.append(("SECURITY", f"{len(incidents)} security incident(s) logged today."))
    done, pending = tasks_info["completed"], tasks_info["pending"]
    if done or pending:
        bits = []
        if done:
            bits.append(f"{len(done)} completed today: {', '.join(done[:3])}")
        if pending:
            bits.append(f"{len(pending)} still pending: {', '.join(p['task'] for p in pending[:3])}")
        sections.append(("TASKS", "; ".join(bits) + "."))
    if focus_progress or focus_streak or distractions:
        pct = round(focus_progress / max(1, focus_goal) * 100)
        sections.append(("FOCUS", f"{focus_progress} of {focus_goal} focus minutes ({pct} percent), "
                                  f"{focus_streak} day study streak, {distractions} distractions blocked."))
    if screen_notes:
        sections.append(("ACTIVITY", screen_notes[0]))
    sections.append(("SYSTEM", f"Power state: {battery_pct}."
                               + ("" if incidents else " No security incidents today.")))
    return sections


def _synthesize(messages: list) -> str:
    """Gemini first, then the shared brain. Returns '' if both fail."""
    system = messages[0]["content"]
    prompt = system + "\n\n" + "\n\n".join(m["content"] for m in messages[1:])
    try:
        from google import genai
        api_key = os.getenv("GEMINI_API_KEY")
        if api_key:
            client = genai.Client(api_key=api_key)
            _synthesize.model = "gemini-2.5-flash"
            return client.models.generate_content(model="gemini-2.5-flash", contents=prompt).text.strip()
    except Exception as e:
        print(f"[Debrief Engine] Gemini synthesis failed, falling back to Groq: {e}")
    try:
        client, model_name = shared.get_brain(smart=True)
        _synthesize.model = model_name
        res = client.chat.completions.create(model=model_name, messages=messages, temperature=0.4)
        return res.choices[0].message.content.strip()
    except Exception as e:
        print(f"[Debrief Engine] Brain synthesis failed: {e}")
        return ""


def _fallback_debrief(title: str, today_date: str, sections: list) -> str:
    parts = [f"Good evening, {title}."]
    parts += [t if t.endswith(".") else t + "." for _, t in sections]
    parts.append("Rest well.")
    return " ".join(parts)


def generate_executive_debrief(speak: bool = True) -> dict:
    """
    Synthesizes and delivers the Evening Executive Debrief.
    Returns:
        {
            "success": bool,
            "spoken_text": str,
            "markdown_path": str,
            "metrics": dict
        }
    """
    today_date = datetime.date.today().strftime("%B %d, %Y")
    now_time = datetime.datetime.now().strftime("%I:%M %p")
    persona = persona_engine.get_active_persona()

    tasks_info = _get_todays_tasks()
    incidents = _get_todays_security_incidents()
    screen_notes = _get_screenpipe_highlights()

    # System metrics
    try:
        battery = psutil.sensors_battery()
        battery_pct = f"{battery.percent}% {'(Charging)' if battery.power_plugged else '(Battery)'}" if battery else "AC Powered"
    except Exception:
        battery_pct = "Nominal"

    # Focus metrics
    focus_progress = getattr(shared, "omega_daily_progress", 0)
    focus_goal = getattr(shared, "omega_daily_goal_minutes", 240)
    focus_streak = getattr(shared, "omega_streak", 0)
    distractions = getattr(shared, "omega_distractions", 0)

    telemetry = {
        "date": today_date,
        "time": now_time,
        "completed_tasks": tasks_info["completed"],
        "pending_tasks": [p["task"] for p in tasks_info["pending"]],
        "focus_minutes": focus_progress,
        "focus_goal_minutes": focus_goal,
        "study_streak_days": focus_streak,
        "distractions_blocked": distractions,
        "security_incidents_count": len(incidents),
        "battery": battery_pct,
        "recent_screen_activity": screen_notes[:3]
    }

    # Same digest contract as briefing_engine (modelled on OpenJarvis' morning_digest):
    # pre-collected data, decreasing importance, zero hallucination, <=200 words, no markup.
    sections = _debrief_sections(tasks_info, incidents, focus_progress, focus_goal,
                                 focus_streak, distractions, battery_pct, screen_notes)
    title = persona.honorific
    system = (
        f"You are {persona.display_name}. {persona.personality_prompt}\n"
        f"Today is {today_date}, {now_time}. Address the user as '{title}'.\n"
        "You receive structured data from today. The data has ALREADY been collected and appears "
        "in the user message inside <collected_data>.\n"
        "Produce a concise spoken evening debrief in decreasing order of importance. Open briefly "
        "with the honorific and end after the last supported item (no sign-off, no advice).\n"
        "Rules:\n"
        "- ONLY facts from the data. Zero hallucination.\n"
        "- NEVER mention disconnected or unavailable sources.\n"
        "- NEVER invent personal context or claim, offer, or suggest actions.\n"
        "- Acknowledge every section that has data, even briefly.\n"
        "- No markdown, emojis, bullets, or headers.\n"
        f"- STRICT LIMIT: {briefing_engine.DIGEST_WORD_LIMIT} words. Be concise.\n"
        f"- Use the honorific no more than {briefing_engine.MAX_HONORIFIC_USES} times."
    )
    collected = "\n".join(f"[{name}] {text}" for name, text in sections)
    user_msg = f"Give the evening debrief.\n<collected_data>\n{collected}\n</collected_data>"

    art = briefing_engine.run_digest(
        "evening", system, user_msg, collected, title, [n for n, _ in sections], _synthesize,
        lambda: _fallback_debrief(title, today_date, sections),
    )
    spoken_script = art.text

    digest_store.save_daily_stats(datetime.date.today().isoformat(), {
        "focus_minutes": focus_progress, "focus_goal": focus_goal, "streak": focus_streak,
        "distractions": distractions, "tasks_completed": len(tasks_info["completed"]),
    })

    # Save structured Markdown dossier
    filename = f"debrief_{datetime.date.today().strftime('%Y-%m-%d')}.md"
    file_path = os.path.join(DEBRIEF_DIR, filename)

    completed_md = "\n".join([f"- [x] {t}" for t in tasks_info["completed"]]) if tasks_info["completed"] else "_No tasks completed today._"
    pending_md = "\n".join([f"- [ ] {p['task']} (Due: {p.get('deadline') or 'Unspecified'})" for p in tasks_info["pending"]]) if tasks_info["pending"] else "_All tasks clear._"

    dossier = f"""# Executive Debrief — {today_date}
**Delivered by:** {persona.display_name}  
**Time of Debrief:** {now_time}  
**Status:** Nominal  

---

### Executive Spoken Brief
> {spoken_script.replace('\n', '\n> ')}

---

### Productivity & Focus Telemetry
- **Daily Focus Time:** {focus_progress} / {focus_goal} minutes ({round((focus_progress / max(1, focus_goal)) * 100)}%)
- **Study Streak:** {focus_streak} day(s)
- **Distractions Intercepted:** {distractions}

### Task Reconciliation
#### Completed Today:
{completed_md}

#### Pending Pipeline:
{pending_md}

### Sentinel & Threat Telemetry
- **Total Security Incidents Today:** {len(incidents)}
- **Power State:** {battery_pct}

---
*Generated autonomously by Alfred OS Protocol.*
"""

    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(dossier)
        print(f"[Debrief Engine] Dossier written to: {file_path}")
    except Exception as e:
        print(f"[Debrief Engine] Failed to save dossier: {e}")

    # Speak and broadcast if requested
    if speak:
        shared.push_log(spoken_script, persona.display_name)
        shared.push_caption(spoken_script)
        shared.push_state("speaking")
        voice_engine.speak(spoken_script)
        shared.push_caption("")
        digest_store.mark_delivered(art.id, "voice")

    try:
        import telegram_notifier
        if telegram_notifier.is_available():
            fields = {"Focus": f"{focus_progress}/{focus_goal} min",
                      "Pending": len(tasks_info["pending"]),
                      "Incidents": len(incidents)}
            if art.score is not None:
                fields["Quality"] = f"{art.score:.1f}/10"
            if telegram_notifier.notify("Evening Debrief", spoken_script, severity="info",
                                        category="Daily Digest", fields=fields):
                digest_store.mark_delivered(art.id, "telegram")
    except Exception as e:
        print(f"[Debrief Engine] Telegram push failed: {e}")

    return {
        "success": True,
        "spoken_text": spoken_script,
        "markdown_path": file_path,
        "metrics": telemetry,
        "timestamp": now_time
    }


def get_latest_debrief() -> dict:
    """Reads the most recent debrief markdown report."""
    try:
        files = sorted([f for f in os.listdir(DEBRIEF_DIR) if f.startswith("debrief_") and f.endswith(".md")], reverse=True)
        if not files:
            return {"found": False, "content": "No debrief reports generated yet."}
        latest_file = os.path.join(DEBRIEF_DIR, files[0])
        with open(latest_file, "r", encoding="utf-8") as f:
            return {"found": True, "filename": files[0], "content": f.read()}
    except Exception as e:
        return {"found": False, "error": str(e)}


if __name__ == "__main__":
    print("Testing Evening Executive Debrief Engine (dry-run without speech)...")
    result = generate_executive_debrief(speak=False)
    print("Debrief Spoken Script Preview:\n", result["spoken_text"][:300], "...")
    print("Saved to:", result["markdown_path"])
