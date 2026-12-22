import threading
import json
import os
import sys
import re
import time
import random
from datetime import datetime

# Add the root directory to path to ensure we can import tools & memory_engine normally
sys.path.append(os.path.dirname(__file__))

# Ensure UTF-8 console output on Windows to support Devanagari Hindi characters without crashing
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

from tools import core_tools
import laptop_commands
import memory_engine
import shared
import persona_engine
import commands
import fact_learner

# ── Pre-compiled Regex Patterns (compiled once at module load) ──
_RE_BRIGHTNESS = re.compile(r'(?:set |change )?brightness (?:to |at )?(\d+)')
_RE_CLOSE_TAB = re.compile(r'close (?:the )?(.+?) tab')
_RE_SWITCH_TAB = re.compile(r'switch to (?:the )?(.+?) tab')
_RE_WHATSAPP = re.compile(r'(?:whatsapp|message)\s+(?:to\s+)?(?:my\s+)?(.+?)\s+(?:saying|that|say)\s+(.+)', re.IGNORECASE)
_RE_WHATSAPP_SIMPLE = re.compile(r'(?:whatsapp|message)\s+(?:to\s+)?(?:my\s+)?(\w+)\s+(.+)', re.IGNORECASE)
_RE_REMINDER = re.compile(r'remind me (?:to|about)?\s+(.+)\s+in\s+(\d+)\s+min', re.IGNORECASE)
_RE_KNOWLEDGE = re.compile(r'^(who|what|where|when|why|how|which|tell me|explain|describe)\b\s+(.+)', re.IGNORECASE)
_RE_INSTAGRAM = re.compile(r'(?:check|read|fetch|scrape) instagram (?:for )?(?:what )?(?:is on )?(?:@)?(\w+)', re.IGNORECASE)

# ── Tool Signal Keywords (checked to decide if a prompt needs tool access) ──
_TOOL_SIGNAL_WORDS = frozenset([
    # Weather
    'weather', 'temperature', 'rain', 'forecast', 'hot', 'cold',
    # Tasks & Reminders
    'remind', 'reminder', 'alarm', 'task', 'tasks', 'todo',
    'journal', 'diary', 'write', 'note',
    # File Operations
    'file', 'create', 'delete', 'rename', 'move', 'open',
    # Time & Scheduling
    'time', 'date', 'schedule', 'calendar', 'meeting', 'meetings', 'event', 'events', 'agenda', 'appointment',
    # Memory
    'remember', 'forget', 'learn', 'fact', 'earlier',
    'screen history', 'seen on screen', 'looking at earlier',
    # System Control
    'launch', 'start', 'mute', 'unmute', 'volume',
    # Media
    'play', 'song', 'music', 'pause', 'resume', 'skip',
    'next track', 'previous', 'now playing', 'currently playing', 'spotify',
    # Messaging
    'whatsapp', 'message', 'text', 'send',
    # Search & Research
    'search', 'google', 'look up', 'find out', 'deep dive', 'deep research', 'swarm', 'research', 'dossier', 'investigate',
    # News & OSINT
    'news', 'headlines', 'briefing', 'earthquake', 'quake',
    'world', 'global', 'happening',
    'email', 'mail', 'osint', 'social media', 'account', 'instagram', 'insta',
    # Market & Stock Intelligence (Amazon Chronos)
    'stock', 'stocks', 'share', 'shares', 'equity', 'equities', 'nifty', 'sensex', 'ticker',
    'market', 'quote', 'chronos', 'prediction',
    # Facial OSINT & Reverse Face Search
    'face', 'facesearch', 'pimeyes', 'faceseek', 'chehra',
    # System Hardware
    'battery', 'brightness', 'wifi', 'bluetooth', 'lock', 'sleep', 'shutdown', 'shut down', 'screenshot',
    # Browser
    'tab', 'tabs', 'browser',
    # Web Fetch
    'fetch', 'read url', 'scrape', 'website', 'url', 'link',
    # Vision & Input Control
    'mouse', 'click', 'type', 'keyboard', 'press', 'screen', 'see', 'vision',
    # Civic
    'crop', 'crops', 'dam', 'reservoir', 'civic', 'alerts',
    'health score', 'updates', 'health', 'healthcare',
    'look', 'holding',
    # Scholar & Library
    'library', 'scholar', 'textbook', 'pdf', 'papers', 'research paper', 'study notes',
])



def _has_keyword(keyword: str, lower: str) -> bool:
    """Whole-word (plural allowed) match, so 'photo' isn't 'hot' and 'train' isn't 'rain'."""
    return re.search(rf'\b{re.escape(keyword)}(?:s|es)?\b', lower) is not None


# Wire up the recall_memories tool (avoids circular import since core_tools loads first)
# This runs at import-time, after both modules are available
core_tools.TOOL_REGISTRY["recall_memories"] = lambda query="": __import__('llm_engine').recall_memories(query)

# --- Configuration ---
from dotenv import load_dotenv
load_dotenv()
USER_NAME = os.getenv("ALFRED_USER_NAME", "User")

# --- Brain Access ---
def chat(messages, options=None, format=None, smart=False):
    """Unified chat function for external modules to use the active brain."""
    client, model_name = shared.get_brain(smart=smart)
    try:
        kwargs = {
            "model": model_name,
            "messages": messages,
        }
        if format == 'json':
            kwargs["response_format"] = {"type": "json_object"}
        if options and 'temperature' in options:
            kwargs["temperature"] = options['temperature']
            
        res = client.chat.completions.create(**kwargs)
        
        # Return an ollama-compatible dictionary so we don't break external callers
        return {
            'model': model_name,
            'message': {
                'content': res.choices[0].message.content
            }
        }
    except Exception as e:
        print(f"[LLM] Chat failed: {e}")
        raise e


# --- Instant canned responses (NO LLM call, 0 seconds) ---
# {sir} is the persona's honorific, {title} how it formally addresses the user, {me} its own name.
# Jarvis and Alfred are composed; Friday is relaxed. One shared chirpy set used to make all three
# sound like the same excitable stranger.
_CANNED_FORMAL = {
    'hello': ["Hello, {sir}.", "Hello, {title}."],
    'hi': ["Hello, {sir}.", "Here, {sir}."],
    'hey': ["Yes, {sir}?", "Here, {sir}."],
    'how are you': ["All systems in order, {sir}. Yourself?", "Quite well, {sir}. And you?"],
    'good morning': ["Good morning, {title}.", "Morning, {sir}."],
    'good evening': ["Good evening, {title}.", "Evening, {sir}."],
    'good night': ["Good night, {sir}.", "Sleep well, {sir}. I'll keep watch."],
    'thank you': ["Of course, {sir}.", "Always, {sir}."],
    'thanks': ["Of course, {sir}.", "Any time, {sir}."],
    'what can you do': ["Music, reminders, your calendar, news, web research, files, apps and whatever is on your screen, {sir}. Ask plainly and I'll tell you if I can't."],
    'who are you': ["{me}, {sir}. I look after your computer, your diary and, where possible, your good sense."],
    'namaste': ["Namaste, {sir}."],
    'kaise ho': ["Sab theek hai, {sir}. Aap sunaiye."],
    'kya haal hai': ["Sab theek hai, {sir}. Aap sunaiye."],
    'shukriya': ["Koi baat nahi, {sir}."],
    'dhanyawad': ["Aapka swagat hai, {sir}."],
}
_CANNED_CASUAL = {
    'hello': ["Hey, {sir}.", "Hey {name}."],
    'hi': ["Hey, {sir}.", "Hey {name}."],
    'hey': ["Yeah, {sir}?", "I'm here."],
    'how are you': ["All good here, {sir}. You?", "Running fine. How about you, {name}?"],
    'good morning': ["Morning, {sir}.", "Morning, {name}."],
    'good evening': ["Evening, {sir}.", "Evening, {name}."],
    'good night': ["Night, {sir}. I've got things here.", "Night, {name}."],
    'thank you': ["Any time, {sir}.", "No problem."],
    'thanks': ["Any time, {sir}.", "Sure thing."],
    'what can you do': ["Music, reminders, calendar, news, research, files, apps, and I can read your screen. If I can't do something I'll say so."],
    'who are you': ["{me}, {sir}. I run things around here."],
    'namaste': ["Namaste, {sir}."],
    'kaise ho': ["Sab badhiya, {sir}. Tum batao."],
    'kya haal hai': ["Sab badhiya, {sir}. Tum batao."],
    'shukriya': ["Arre, koi baat nahi."],
    'dhanyawad': ["Koi baat nahi, {sir}."],
}
_RE_TRAILING_NAME = re.compile(r"[\s,]+(?:alfred|jarvis|friday)$")


def _get_canned_response(prompt: str):
    """Return instant response for common phrases, or None."""
    lower = prompt.lower().strip().rstrip('?!.,')
    lower = re.sub(r"\bu\b", "you", _RE_TRAILING_NAME.sub("", lower))
    words = lower.split()

    # If the user is asking a longer question/command, don't interrupt it with a canned greeting.
    if len(words) > 4:
        return None

    persona = persona_engine.get_active_persona()
    table = _CANNED_CASUAL if persona.name == "friday" else _CANNED_FORMAL
    for key, responses in table.items():
        if lower == key or (lower.startswith(f"{key} ") and len(words) <= 3) or key in words and len(words) <= 3:
            return random.choice(responses).format(
                name=USER_NAME, sir=persona.honorific, title=persona.get_title(USER_NAME),
                me=_spoken_name(persona))
    return None


def _spoken_name(persona) -> str:
    """"J.A.R.V.I.S." is spelled out letter by letter when spoken; say the name."""
    return persona.name.capitalize()

# --- Semantic Memory Helpers ---
_TRIVIAL_PATTERNS = {
    'hello', 'hi', 'hey', 'thanks', 'thank you', 'ok', 'okay', 'bye',
    'good morning', 'good evening', 'good night', 'good afternoon',
    'how are you', 'what can you do', 'who are you', 'yes', 'no', 'sure',
    'go to sleep', 'standby', 'dismissed', 'sleep', 'exit', 'quit',
}

_RE_CLARIFYING = re.compile(r"\b(?:could|can|would) you (?:please )?(?:clarify|specify)\b", re.IGNORECASE)

def _should_remember(user_msg: str, alfred_response: str) -> bool:
    """Determines if a conversation exchange is worth storing in semantic memory."""
    lower = user_msg.lower().strip().rstrip('?!.,')
    # Skip trivial exchanges
    if lower in _TRIVIAL_PATTERNS:
        return False
    # Skip very short exchanges (likely greetings or one-word answers)
    if len(user_msg.split()) < 3 and len(alfred_response.split()) < 5:
        return False
    # Skip tool-only fast-path responses that just echo data
    if alfred_response.startswith("Here's what I found"):
        return False
    # Skip error responses
    if 'error' in alfred_response.lower()[:30]:
        return False
    # "Could you clarify ...?" means it wasn't understood. Remembering it teaches him to ask again.
    if _RE_CLARIFYING.search(alfred_response):
        return False
    return True

def _auto_save_memory(user_msg: str, alfred_response: str):
    """Silently stores a conversation exchange in semantic memory if it's meaningful."""
    if not _should_remember(user_msg, alfred_response):
        return
    try:
        # Combine user message and response into a single memory chunk
        memory_text = f"User asked: {user_msg}. Alfred responded: {alfred_response[:200]}"
        memory_engine.store_memory(memory_text, category='conversation')

        # Auto-extract entities and relationships into the Knowledge Graph (Second Brain)
        try:
            import knowledge_graph
            import threading
            threading.Thread(
                target=knowledge_graph.extract_and_link_from_text,
                args=(f"User: {user_msg}\nAlfred: {alfred_response}",),
                daemon=True,
                name="KG-Extractor"
            ).start()
        except Exception:
            pass
    except Exception as e:
        print(f"[Memory] Auto-save failed (non-critical): {e}")

def recall_memories(query: str) -> str:
    """Searches Alfred's semantic memory for information relevant to the query."""
    results = memory_engine.search_memories(query, top_k=5)
    if not results:
        return "No relevant memories found."
    output = "Relevant memories:\n"
    for r in results:
        output += f"- {r['content']} (similarity: {r['similarity']}, from: {r['created_at'][:10]})\n"
    return output.strip()

def get_status_report() -> str:
    """Compiles a comprehensive butler status briefing of the user's workspace, tasks, and system."""
    import psutil
    persona = persona_engine.get_active_persona()
    title = persona.get_title(USER_NAME)
    
    parts = []
    
    # 1. Pending Tasks / Reminders
    try:
        pending = memory_engine.get_pending_tasks()
        if pending:
            task_count = len(pending)
            first_tasks = [t['task'] for t in pending[:3]]
            tasks_str = ", ".join(f"'{t}'" for t in first_tasks)
            if task_count > 3:
                parts.append(f"You have {task_count} pending tasks, including {tasks_str} and {task_count - 3} more")
            else:
                parts.append(f"You have {task_count} pending task{'s' if task_count > 1 else ''}: {tasks_str}")
        else:
            parts.append("Your task list is completely clear")
    except Exception:
        pass

    # 1b. Google & Samsung Calendar Schedule
    try:
        from tools import calendar_tools
        cal_summary = calendar_tools.get_today_events_summary()
        if cal_summary and "no scheduled" not in cal_summary.lower():
            parts.append(cal_summary)
    except Exception:
        pass

    # 2. Focus / Study Protocol
    if getattr(shared, 'omega_active', False):
        mins_left = getattr(shared, 'omega_phase_remaining', 0) // 60
        parts.append(f"Focus Mode is active in {getattr(shared, 'omega_phase', 'focus')} phase with {mins_left} minutes remaining")
    
    # 3. System Health
    try:
        battery = psutil.sensors_battery()
        if battery:
            plugged_str = "plugged in" if battery.power_plugged else "on battery"
            parts.append(f"battery is at {battery.percent}% ({plugged_str})")
        cpu = psutil.cpu_percent()
        if cpu and cpu > 80:
            parts.append(f"CPU load is elevated at {cpu}%")
    except Exception:
        pass
        
    # 4. Spotify
    try:
        sp = core_tools.get_now_playing()
        if sp and all(x not in sp.lower() for x in ["nothing is currently playing", "not playing", "error", "no active"]):
            clean_sp = sp.replace("Currently playing: ", "").replace("Now playing: ", "").replace("Playing: ", "").strip()
            parts.append(f"music playing is {clean_sp}")
    except Exception:
        pass
        
    # 5. Sentry
    if getattr(shared, 'sentry_active', False):
        parts.append(f"Sentry vision is active (threat level: {getattr(shared, 'threat_level', 'none')})")

    status_body = ". ".join(parts) if parts else "All systems operating normally"
    return f"Here is your status report, {title}. {status_body}. All systems are optimal."

# --- Tool keywords for fast-path detection ---
_TOOL_KEYWORDS = {
    'weather': 'check_weather', 'temperature': 'check_weather', 'rain': 'check_weather',
    'hot': 'check_weather', 'cold': 'check_weather', 'weather forecast': 'check_weather', 'mausam': 'check_weather',
    'journal': 'read_journal', 'diary': 'read_journal',
    'earthquake': 'get_earthquakes', 'earthquakes': 'get_earthquakes', 'quake': 'get_earthquakes', 'seismic': 'get_earthquakes',
    'briefing': 'daily_briefing', 'brief me': 'daily_briefing', 'intelligence briefing': 'daily_briefing',
    'news': 'get_news', 'headlines': 'get_news', 'brief': 'daily_briefing',
    'around the world': 'get_news',
    'world news': 'get_news', 'world updates': 'get_news', 'current events': 'get_news',
    'global news': 'get_news', 'whats happening': 'get_news', "what's happening": 'get_news',
    'whats going on': 'get_news', "what's going on": 'get_news',
    'battery': 'get_battery_status', 'charging': 'get_battery_status', 'charger': 'get_battery_status',
    'tabs': 'list_browser_tabs', 'tab': 'list_browser_tabs',
    'crop': 'generate_district_health_score', 'dam': 'generate_district_health_score', 'civic': 'generate_district_health_score',
    'reservoir': 'generate_district_health_score', 'alerts': 'generate_district_health_score',
    'health score': 'generate_district_health_score', 'updates': 'generate_district_health_score',
    'healthcare': 'generate_district_health_score', 'health': 'generate_district_health_score',
    'what am i holding': 'analyze_webcam_local', 'what do you see': 'analyze_webcam_local',
    'look at this': 'analyze_webcam_local', 'vision': 'analyze_webcam_local', 'look at me': 'analyze_webcam_local',
    'what is in front': 'analyze_webcam_local'
}

_SHORTCUT_MAX_WORDS = 14
_RE_OWN_JOURNAL = re.compile(r"\b(?:my|read|open|show)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:journal|diary)\b|^(?:journal|diary)$")

def _detect_tool_shortcut(prompt: str):
    """Check if the user's query obviously maps to a single tool, bypassing LLM for the tool-call step."""
    lower = prompt.lower()
    # Market, financial, and face-search queries take precedence over generic keywords
    if any(k in lower for k in ['stock', 'share', 'market', 'ticker', 'nifty', 'sensex', 'chronos', 'face search', 'facesearch', 'reverse face']):
        return None
    # Specific fast paths that contain a generic keyword ('tab', 'briefing') win
    if _RE_CLOSE_TAB.search(lower) or _RE_SWITCH_TAB.search(lower) or any(t in lower for t in commands.CHIEF_OF_STAFF_TRIGGERS):
        return None
    # A long sentence that happens to contain "journals" or "health" is not a one-word command
    if len(lower.split()) > _SHORTCUT_MAX_WORDS:
        return None
    for keyword, tool_name in _TOOL_KEYWORDS.items():
        if _has_keyword(keyword, lower):
            if tool_name == 'read_journal' and not _RE_OWN_JOURNAL.search(lower):
                continue
            return tool_name
    return None

def prewarm_model():
    """Background pre-warming task run at boot to eliminate first-call cold-start latencies."""
    try:
        # Pre-warm semantic memory embedding model
        memory_engine.search_memories("warmup", top_k=1)
    except Exception:
        pass
    try:
        # Embed the tool catalogue so the agent's first request doesn't pay for it
        import agent_brain
        agent_brain.warm()
    except Exception:
        pass
    try:
        # Pre-warm LLM brain connection
        client, model_name = shared.get_brain()
        client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=1
        )
    except Exception:
        pass

# --- Sensors ---
def _get_time_of_day() -> str:
    hour = datetime.now().hour
    if 5 <= hour < 12: return "morning"
    elif 12 <= hour < 17: return "afternoon"
    elif 17 <= hour < 21: return "evening"
    else: return "night"

# --- System Prompt & Multi-Agent Defs ---
AGENT_PROFILES = {
    "osint": {
        "role": "You are the OSINT & Financial Intelligence Agent. You handle web searching, stock quotes, Amazon Chronos financial market forecasts (Indian equities NSE/BSE and US equities), reverse face search OSINT, news, weather, real-world data, and Multi-Agent deep swarm research.",
        "tools": 'check_weather(), search_web(query), get_stock_quote(symbol), forecast_stock(symbol, days?), reverse_face_search(image_path?), get_news(topic?), get_earthquakes(), daily_briefing(), reverse_email_lookup(email), generate_district_health_score(district_slug?), stealth_fetch_url(url), deep_research_swarm(topic)'
    },
    "system": {
        "role": "You are the System & Developer Agent. You have full physical control over the desktop (mouse/keyboard), you CAN see the screen using analyze_screen, and you can inspect git, scan secret leaks, clean workspaces, run terminal commands, and record meeting minutes. YOU MUST USE YOUR TOOLS.",
        "tools": 'create_file(filepath,content), delete_file(filepath), rename_file(old,new), move_file(src,dest), organize_workspace(dir), launch_application(app), toggle_system_volume(action), play_music(song), get_battery_status(), set_brightness(level), toggle_wifi(action), toggle_bluetooth(action), lock_pc(), sleep_pc(), shutdown_pc(), set_volume(level), take_screenshot(), analyze_screen(query), get_screen_info(), mouse_move_and_click(x,y,button,double_click), keyboard_type(text,press_enter), keyboard_press(key), keyboard_hotkey(key1,key2), learn_new_skill(skill), git_status_diff(repo_path?), git_smart_commit(commit_message?,repo_path?), scan_leaked_secrets(target_path?), clean_dev_workspace(root_dir?), run_terminal_command(command,cwd?), meeting_notetaker(action,title?)'
    },
    "memory": {
        "role": "You are the Memory and Scholar Agent. You handle reminders, calendar events (Google & Samsung Calendar), facts, journaling, Knowledge Graph relationships, and you can query the user's Photographic Screen Memory or local document Library.",
        "tools": 'set_dynamic_reminder(minutes,topic), add_reminder(task,deadline?), list_reminders(), complete_reminder(task_id), delete_reminder(task_id), clear_all_reminders(), get_calendar_events(days?), create_calendar_event(title,start_time,duration_minutes?,description?,location?), delete_calendar_event(query), remember_fact(fact), forget_fact(fact_id), journal_entry(content), read_journal(), query_library(query), recall_memories(query), query_knowledge_graph(entity_name)'
    },
    "communications": {
        "role": "You are the Communications Agent. You handle sending messages.",
        "tools": 'send_whatsapp(contact_name, message)'
    },
    "browser": {
        "role": "You are the Browser Agent. You control and read browser tabs across Chrome, Edge, and Brave.",
        "tools": 'list_browser_tabs(), close_browser_tab(title), switch_browser_tab(title), open_browser_tab(url), read_browser_tab(title?)'
    }
}

def _agent_context_section() -> str:
    """Pending tasks, facts, memories, activity, mood and KG context for a sub-agent."""
    context_section = ""
    pending = memory_engine.get_pending_tasks()
    if pending:
        task_lines = "\n".join(f"  ID: {t['id']} | Task: {t['task']} | Added: {t['added_at'][:10]}" for t in pending)
        context_section += f"\nPENDING TASKS:\n{task_lines}"
        
    facts = memory_engine.get_user_facts()
    if facts:
        fact_lines = "\n".join(f"  ID: {f['id']} | Fact: {f['fact']}" for f in facts)
        context_section += f"\nKNOWN FACTS ABOUT MASTER {USER_NAME}:\n{fact_lines}"

    # --- NEW: Inject semantic memories relevant to recent conversation ---
    try:
        if _conversation_history:
            last_user_msg = ""
            for msg in reversed(_conversation_history):
                if msg['role'] == 'user':
                    last_user_msg = msg['content']
                    break
            if last_user_msg:
                relevant_memories = memory_engine.search_memories(last_user_msg, top_k=3)
                if relevant_memories:
                    mem_lines = "\n".join(f"  - {m['content']}" for m in relevant_memories)
                    context_section += f"\nRELEVANT MEMORIES (from past interactions):\n{mem_lines}"
    except Exception:
        pass  # Non-critical — don't break the agent if memory search fails

    # --- NEW: Inject contextual awareness (what the user is currently doing) ---
    try:
        import shared
        if shared.context_current_activity and shared.context_current_activity != "idle":
            import time as _time
            activity_duration = int((_time.time() - shared.context_activity_since) / 60) if shared.context_activity_since > 0 else 0
            context_section += f"\nCURRENT CONTEXT: User has been {shared.context_current_activity} for {activity_duration} minutes. Presence: {shared.context_presence}."
    except Exception:
        pass  # Non-critical

    # --- NEW: Inject Emotional Intelligence / Mood Adaptation ---
    try:
        import mood_engine
        mood_mod = mood_engine.get_mood_prompt_modifier()
        if mood_mod:
            context_section += f"\n{mood_mod}"
    except Exception:
        pass

    # --- NEW: Inject Knowledge Graph context if relevant ---
    try:
        if _conversation_history:
            last_text = _conversation_history[-1]["content"]
            import knowledge_graph
            kg_info = knowledge_graph.query_knowledge_summary(last_text)
            if kg_info:
                context_section += f"\n{kg_info}"
    except Exception:
        pass
    context_section += _room_section()
    return context_section


def _build_agent_prompt(agent_name: str) -> str:
    now = datetime.now()
    time_of_day = _get_time_of_day()
    now_str = now.strftime("%A, %B %d, %Y at %I:%M %p")
    context_section = _agent_context_section()

    profile = AGENT_PROFILES.get(agent_name, AGENT_PROFILES["osint"])
    
    # Dynamically inject learned skills into the system agent
    agent_tools = profile['tools']
    if agent_name == "system":
        try:
            sandbox_dir = os.path.join(os.path.dirname(__file__), "Alfred_Workspace", "sandbox_skills")
            if os.path.exists(sandbox_dir):
                funcs = [f[:-3] for f in os.listdir(sandbox_dir) if f.endswith(".py") and not f.startswith("__")]
                if funcs:
                    custom_tools_str = ", ".join([f"{f}()" for f in funcs])
                    agent_tools += f", {custom_tools_str}"
        except Exception:
            pass

    user_home = os.path.expanduser("~").replace("\\", "/")
    workspace_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "Alfred_Workspace")).replace("\\", "/")
    
    import persona_engine
    persona = persona_engine.get_active_persona()
    title = persona.get_title(USER_NAME)
    return f"""{profile['role']} You are a sub-agent of {persona.display_name} running on {title}'s computer.
Date: {now_str} ({time_of_day}){context_section}

OUTPUT FORMAT RULES:
1. You MUST output ONLY raw, valid JSON. 
2. DO NOT wrap your output in ```json or ``` markdown blocks.
3. DO NOT output any conversational text outside of the JSON object.
4. STRICT LENGTH LIMITS: Keep 'thought' extremely short. Keep 'response' under 1-2 sentences. DO NOT hallucinate or add imaginary text.
Schema: {{"thought": "your reasoning", "tools_to_call": [{{"tool": "tool_name", "kwargs": {{"param_name": "value"}} }}], "response": "spoken text only if finished"}}
Tools: {agent_tools}
Paths: Downloads={user_home}/Downloads/ Documents={user_home}/Documents/ Workspace={workspace_path}/
Rules: You are software. Be concise, factual, and think step-by-step in the 'thought' field before acting."""

# --- Conversation History (Persistent across sessions via SQLite) ---
# Only a conversation still going on: he copies the style and even the sentences of whatever is in
# here, so last week's chat made him repeat last week's replies. Older things come from memory.
_HISTORY_MAX_GAP_MIN = 30
_turn_source = "text"  # where the current turn came from; see generate_response
_conversation_history = memory_engine.load_recent_history(20, max_age_minutes=_HISTORY_MAX_GAP_MIN)
_last_turn_at = time.time()
print(f"[System] Loaded {len(_conversation_history)} conversation turns from previous sessions.")
_MAX_HISTORY = 20  # Prevent unbounded memory growth

def _needs_tools(prompt: str) -> bool:
    """Check if the prompt likely needs tool access."""
    lower = prompt.lower()
    return any(_has_keyword(word, lower) for word in _TOOL_SIGNAL_WORDS)

def _safe_print(text: str):
    """Prints text safely on Windows terminals without crashing on unsupported Unicode characters."""
    try:
        print(text)
    except (UnicodeEncodeError, UnicodeDecodeError):
        try:
            print(text.encode('ascii', errors='replace').decode('ascii'))
        except Exception:
            pass

def _fast_respond(prompt: str, speech: str, t0: float, save_memory: bool = True, tts_callback=None) -> str:
    """Common handler for all fast-path responses. Logs, saves history, and returns."""
    global _conversation_history
    _conversation_history.append({'role': 'user', 'content': prompt})
    _conversation_history.append({'role': 'assistant', 'content': speech})
    memory_engine.save_conversation_turn('user', prompt)
    memory_engine.save_conversation_turn('assistant', speech)
    if save_memory:
        _auto_save_memory(prompt, speech)
    p = persona_engine.get_active_persona()
    _safe_print(f"\n[{p.display_name} says]: {speech}  ({time.time()-t0:.1f}s)")
    if tts_callback:
        tts_callback(speech)
    return speech

# Voice, HUD and Telegram threads all call generate_response; serialize them so
# _conversation_history and multi-step tool loops never interleave.
_response_lock = threading.RLock()


def generate_response(prompt: str, tts_callback=None, source: str = "text") -> str:
    """source="voice" for words heard by the microphone (a spoken "confirm" is then owner-checked)."""
    global _last_turn_at, _turn_source
    with _response_lock:
        _turn_source = source
        t0 = time.time()
        if t0 - _last_turn_at > _HISTORY_MAX_GAP_MIN * 60:
            _conversation_history.clear()
        _last_turn_at = t0
        core_tools.begin_user_turn()
        confirmation_reply = core_tools.handle_confirmation_reply(prompt, source=source)
        if confirmation_reply is not None:
            return _fast_respond(prompt, laptop_commands._spoken(confirmation_reply), t0, save_memory=False, tts_callback=tts_callback)
        return _generate_response_unlocked(prompt, tts_callback)


def settle_approval(decision: str, expected_id=None):
    """The Allow / Deny / Always buttons (console, notch, Telegram). Allowing also finishes whatever was
    waiting on it, so this can take a while. Returns what to tell the user, or None if nothing was pending."""
    if expected_id is None:
        expected_id = (core_tools.pending_action_info() or {}).get("id")
        if expected_id is None:
            return None
    if decision == "cancel":
        return core_tools.handle_confirmation_reply("cancel", expected_id=expected_id)
    with _response_lock:              # not in the middle of another conversation turn
        core_tools.begin_user_turn()
        if decision == "always":
            result = core_tools.allow_pending_always(expected_id=expected_id)
        else:
            result = core_tools.handle_confirmation_reply("confirm", expected_id=expected_id)
        if result is not None:
            _conversation_history.append({'role': 'user', 'content': '(approved)'})
            _conversation_history.append({'role': 'assistant', 'content': str(result)[:600]})
        return result


_ACTION_VERBS = (
    r"search|find|look up|look for|check|get|fetch|read|list|summari[sz]e|play|open|launch|close|save|send|"
    r"message|text|tell|email|mail|reply|draft|remind|set|create|make|add|delete|move|rename|copy|block|book|"
    r"schedule|cancel|turn|switch|start|stop|pause|skip|mute|lock|journal|remember|note|write|let me know|ping|"
    r"run|install|uninstall|update|upgrade|kill|fix|build|test|commit|push|pull|clone|zip|unzip|extract|organi[sz]e|sort|clean|edit|"
    r"click|type|press|paste|minimi[sz]e|maximi[sz]e|download|deploy|restart|undo|count"
)
_RE_MULTI_STEP = [re.compile(p) for p in (
    rf"\b(?:{_ACTION_VERBS})\b.+?\b(?:and|&)\s+(?:then\s+|also\s+)?(?:{_ACTION_VERBS})\b",  # check X and send Y
    rf"\bif\b.+\b(?:{_ACTION_VERBS})\b",                       # if it rains, remind me
    rf"\b(?:{_ACTION_VERBS})\b.+\bif\b",                       # remind me if ...
    rf"\b(?:and then|after that|afterwards|once (?:that's|it's|you're) done)\s*,?\s*(?:{_ACTION_VERBS})\b",
    rf"\bthen\s+(?:{_ACTION_VERBS})\b",
)]


# "open notepad and play believer": the fast path already splits these deterministically
_RE_FAST_COMPOUND = re.compile(r"^(?:open|launch|start)\s+[\w .]+?\s+and\s+play\b")


def _is_multi_step(lower: str) -> bool:
    """Requests with two actions or a condition: keyword shortcuts would only do the first half."""
    if len(lower.split()) < 5 or _RE_FAST_COMPOUND.search(lower):
        return False
    return any(p.search(lower) for p in _RE_MULTI_STEP)


def _generate_response_unlocked(prompt: str, tts_callback=None) -> str:
    """Routes one request through the stages below; the first stage to answer wins."""
    turn = _Turn(prompt, time.time(), tts_callback)
    reply = _route_direct_address(turn)
    if reply is not None:
        return reply

    p = persona_engine.get_active_persona()
    print(f"\n[{p.display_name} is thinking...]")

    if not _match_intro(turn):
        parts = _split_compound(turn.lower)
        if parts:
            return _run_compound(turn, parts)

    if _native_agent_enabled() and _is_multi_step(turn.lower) and not _match_intro(turn):
        print("[Router] Multi-step request, going straight to the agent.")
        turn.must_act = True
        return _agent_path(turn)
    return _route_one(turn)


def _route_one(turn) -> str:
    """One self-contained request: the first routing stage to answer wins, else chat or the agent."""
    for stage in _ROUTING_STAGES:
        reply = stage(turn)
        if reply is not None:
            return reply

    if not _needs_tools(turn.prompt):
        return _chat_path(turn)
    # The native agent chains steps itself; the orchestrator only helps the legacy loop
    if not _native_agent_enabled():
        reply = _orchestrator_path(turn)
        if reply is not None:
            return reply
    return _agent_path(turn)


# ═══ Several independent things in one breath ═══
# "play believer and set the volume to 40", "open notepad and chrome", "what's the weather and do I
# have any meetings". Each half is an ordinary command the fast routes already handle in
# milliseconds, so the sentence is split and each part routed on its own. This used to go to the
# tool-calling agent: three model calls, most of a minute's token allowance, and in testing it
# either ran out of allowance mid-way ("I couldn't finish that") or did something else entirely
# (opened a YouTube link for "play some lofi", resumed playback for "open spotify").
# The agent still gets anything where one step needs the result of another.

_RE_COMPOUND_SPLIT = re.compile(
    r"\s*(?:[,;]\s*and then\s+|[,;]\s*and also\s+|[,;]\s*then\s+|[,;]\s*and\s+|\s+and then\s+|\s+and also\s+|"
    r"\s+after that\s+|\s+then\s+|\s+also\s+|\s+and\s+|\s*;\s*|\s*,\s+)")
_RE_STRONG_JOIN = re.compile(r"\b(?:and then|and also|after that|then|also)\b|;")
_RE_COMMAND_START = re.compile(
    r"^(?:open|launch|start|close|quit|minimi[sz]e|maximi[sz]e|snap|put|play|pause|resume|skip|stop|set|turn|increase|decrease|lower|raise|reduce|mute|unmute|"
    r"remind me|take a|take the|lock|check|show|tell me|read|search|switch|create|add|delete|dim|brighten|"
    r"what|whats|what's|how|when|who|where|which|do i|did i|is there|are there|is it|will it|am i|have i)\b")
_BARE_COMMANDS = {"pause", "resume", "skip", "mute", "unmute", "stop", "next", "previous"}
# Commands whose argument is free text that may itself contain "and <verb>": "remind me to call mom and open the gate"
_RE_FREE_TEXT_COMMAND = re.compile(
    r"^(?:remind me|set a reminder|add (?:a )?(?:task|reminder|note)|note|remember|journal|tell \w+|send|message|text|whatsapp|"
    r"email|mail|write|type|search|google|look up)\b")
# A later step that uses an earlier step's result: that needs the agent
_RE_DEPENDENT_STEP = re.compile(
    r"\b(?:send|share|forward|summari[sz]e|save|email|mail|message|text|whatsapp|block|book|add|note|read|open|play|tell \w+)\s+"
    r"(?:it|that|them|this|those|one|the result|the same)\b|\bif\b|\bwhen it\b|\bonce\b|\bunless\b")
_RE_PROJECT_STEP = re.compile(r"\b(?:dev |the )?(?:server|tests?|build|script|command|npm|git|pip|terminal|there|inside)\b")
_RE_POLITE_LEAD = re.compile(r"^(?:(?:hey|ok|okay|please|can you|could you|will you|would you|jarvis|alfred|friday|just|first|now)[, ]+)+")
_INHERIT_VERBS = ("open", "launch", "start", "close")


def _is_command_clause(clause: str) -> bool:
    return clause in _BARE_COMMANDS or (len(clause.split()) >= 2 and bool(_RE_COMMAND_START.match(clause)))


def _split_compound(lower: str):
    """["play believer", "set the volume to 40"] for a sentence of independent commands, else None."""
    text = _RE_POLITE_LEAD.sub("", lower.strip())
    if len(text.split()) < 3 or _RE_DEPENDENT_STEP.search(text):
        return None
    if _RE_PROJECT_STEP.search(text):
        return None  # "open intazaam in vs code and start the dev server": the second half means that project
    if _RE_KNOWLEDGE.match(text):
        return None  # "who won the world cup and what was the score" is one question, not two searches
    parts = [p.strip(" ,.") for p in _RE_COMPOUND_SPLIT.split(text)]
    parts = [_RE_POLITE_LEAD.sub("", p) for p in parts if p]
    if not 2 <= len(parts) <= 4:
        return None
    # "open notepad and chrome": the second half borrows the verb
    for i in range(1, len(parts)):
        verb = parts[i - 1].split()[0]
        if verb in _INHERIT_VERBS and not _is_command_clause(parts[i]) and len(parts[i].split()) <= 3:
            parts[i] = f"{verb} {parts[i]}"
    if not all(_is_command_clause(p) for p in parts):
        return None
    if _RE_FREE_TEXT_COMMAND.match(parts[0]) and not _RE_STRONG_JOIN.search(text):
        return None      # could be one reminder / message whose text contains "and"
    return parts


_RE_REPEATED_LEAD_IN = re.compile(
    r"^(?:right away|here's what i found|done|certainly|of course|very well|very good)[,]?\s+(?:sir|boss|master \w+|mr\.? \w+)[.;,]\s+",
    re.IGNORECASE)


def _run_compound(turn, parts: list) -> str:
    print(f"[Router] {len(parts)} separate requests: {parts}")
    position = [0]

    def tidy(sentence: str) -> str:
        # "Right away, sir." once is polite; before every part it is a tic
        text = str(sentence)
        if position[0] > 0:
            trimmed = _RE_REPEATED_LEAD_IN.sub("", text)
            if trimmed:
                text = trimmed[:1].upper() + trimmed[1:]
        return text

    def speak(sentence):
        # a part that turns out not to be for him must not be read out as "[IGNORE]"
        if turn.tts_callback and str(sentence).strip() != "[IGNORE]":
            turn.tts_callback(tidy(sentence))

    replies = []
    for i, part in enumerate(parts):
        position[0] = i
        sub = _Turn(part, turn.t0, speak if turn.tts_callback else None)
        try:
            reply = _route_one(sub)
        except Exception as e:
            print(f"[Router] '{part}' failed: {e}")
            reply = f"I couldn't do the part about {part}."
            speak(reply)
        if reply and str(reply).strip() != "[IGNORE]":
            replies.append(tidy(str(reply).strip()))
    if not replies:
        return "[IGNORE]"
    return " ".join(replies)


_RE_LEADING_FILLER = re.compile(r'^(?:(?:um+|uh+|erm|hmm+|so|okay|ok)[,.]?\s+)+')


# Hindi-script command words -> the Hinglish spellings the fast paths match ("गाना बजाओ" -> "gaana bajao").
# Only this small command vocabulary is converted; anything else is left for the LLM as written.
_DEVANAGARI_WORDS = {
    'गाना': 'gaana', 'गाने': 'gaane', 'गान': 'gaana', 'बजाओ': 'bajao', 'चलाओ': 'chalao', 'सुनाओ': 'sunao',
    'लगाओ': 'lagao', 'बंद': 'band', 'करो': 'karo', 'शुरू': 'shuru', 'अगला': 'agla', 'पिछला': 'pichla',
    'रोको': 'ruko', 'चालू': 'chalu', 'मेरा': 'mera', 'मेरे': 'mere', 'कुछ': 'kuch', 'कौन': 'kaun', 'सा': 'sa',
    'है': 'hai', 'ये': 'ye', 'यह': 'ye', 'याद': 'yaad', 'दिलाना': 'dilana', 'दिलाओ': 'dilao', 'मिनट': 'minute',
    'घंटे': 'ghante', 'में': 'mein', 'कल': 'kal', 'का': 'ka', 'शेड्यूल': 'schedule', 'बताओ': 'batao',
    'मौसम': 'mausam', 'पॉज़': 'pause', 'रोकिए': 'ruko', 'वापस': 'wapas',
}
_RE_DEVANAGARI = re.compile(r'[\u0900-\u097F]')


def _romanize_commands(text: str) -> str:
    """Swap known Hindi-script command words for Hinglish; text without Devanagari is returned untouched."""
    if not _RE_DEVANAGARI.search(text):
        return text
    words = re.split(r'[\s\u0964,.?!]+', text)
    return ' '.join(_DEVANAGARI_WORDS.get(w, w) for w in words if w)


class _Turn:
    """One user request as it moves through the routing stages."""

    def __init__(self, prompt: str, t0: float, tts_callback=None):
        self.t0 = t0
        self.tts_callback = tts_callback
        self.set_prompt(prompt)

    def set_prompt(self, prompt: str):
        self.prompt = prompt
        # Whisper adds end punctuation and keeps fillers: "Um, what time is it?"
        self.lower = _romanize_commands(_RE_LEADING_FILLER.sub('', prompt.lower().strip()).rstrip('.?!, '))

    def reply(self, speech: str, save_memory: bool = True, speak: bool = True) -> str:
        """Finish the turn through _fast_respond (history, memory, log, TTS)."""
        callback = self.tts_callback if speak else None
        return _fast_respond(self.prompt, speech, self.t0, save_memory=save_memory, tts_callback=callback)

    def say(self, text: str):
        """Speak an interim progress line before a slow tool runs."""
        if self.tts_callback:
            self.tts_callback(text)


def _run_routes(turn: _Turn, routes) -> str:
    """Try each (matcher, handler) pair in order.

    A matcher returns a falsy value to skip. A handler returns the reply, or
    None to fall through to the next route.
    """
    for matcher, handler in routes:
        match = matcher(turn)
        if match:
            reply = handler(turn, match)
            if reply is not None:
                return reply
    return None


def _contains_any(*phrases):
    return lambda turn: any(p in turn.lower for p in phrases)


def _starts_with_any(*prefixes):
    return lambda turn: turn.lower.startswith(prefixes)


def _regex_search(pattern):
    return lambda turn: pattern.search(turn.lower)


def _tool_reply(tool_name: str, kwargs: dict, template: str = "{}"):
    """Handler that runs one tool with fixed kwargs and speaks its result."""
    def handler(turn, _match):
        tool_result = core_tools.execute_tool(tool_name, kwargs)
        return turn.reply(template.format(tool_result))
    return handler


# ═══ Stage 1: direct persona addressing, intents and canned replies ═══

# Common Whisper mishearings of the wake word
_RE_MISHEARD_ALFRED = re.compile(r'^\s*(?:alford|alfread|alfredo|elfred|alfrid|al fred)\b[,.:]?\s*', re.IGNORECASE)


def _route_direct_address(turn: _Turn):
    """Handle "Friday, ..." style addressing. May rewrite the turn's prompt."""
    prompt = _RE_MISHEARD_ALFRED.sub('alfred, ', turn.prompt, count=1)
    addressed_target, remaining_cmd = persona_engine.check_direct_address(prompt)
    if not addressed_target:
        return None
    if addressed_target != persona_engine.get_active_persona().name:
        persona_engine.switch_persona(addressed_target)
    if remaining_cmd.strip():
        turn.set_prompt(remaining_cmd)
        return None
    p = persona_engine.get_active_persona()
    if addressed_target == 'friday':
        reply = f"Hey {p.honorific}, what's the plan?"
    elif addressed_target == 'jarvis':
        reply = f"At your service, {p.honorific}."
    else:
        reply = f"Alfred here, {p.get_title(USER_NAME)}."
    return turn.reply(reply)


_TIME_QUERIES = {'what time is it', 'what is the time', 'tell me the time', 'current time'}
_STUDY_CONFIRM_WORDS = ['yes', 'yeah', 'sure', 'do it', 'confirm', 'start']
_STUDY_START_PHRASES = ['i am studying', 'time to study', 'start protocol omega', 'start focus mode', 'study mode']
_STUDY_STOP_PHRASES = ['stop studying', 'stop protocol omega', 'stop focus mode', 'deactivate protocol omega',
                       *commands.FOCUS_DEACTIVATE]
_CREATE_ROUTINE_PREFIXES = ('create a routine', 'create routine', 'make a routine', 'new routine')
_PERSONA_MENU_PHRASES = ["switch persona", "change persona", "switch voice", "change voice", "switch personality"]


def _reply_current_time(turn, _match):
    current_time = datetime.now().strftime('%I:%M %p').lstrip('0')
    return turn.reply(f"It is currently {current_time}, sir.")


def _is_awaiting_study_confirmation(turn):
    return getattr(shared, 'awaiting_study_confirmation', False)


def _reply_study_confirmation(turn, _match):
    shared.awaiting_study_confirmation = False
    if any(w in turn.lower for w in _STUDY_CONFIRM_WORDS):
        import study_mentor
        return turn.reply(study_mentor.activate())
    return turn.reply("Very well, sir. Protocol Omega remains on standby.")


def _reply_study_start(turn, _match):
    import study_mentor
    if study_mentor.is_active():
        return turn.reply("Protocol Omega is already active, sir.")
    shared.awaiting_study_confirmation = True
    return turn.reply("Shall I initiate Protocol Omega, sir?", save_memory=False)


def _reply_study_stop(turn, _match):
    import study_mentor
    if study_mentor.is_active():
        return turn.reply(study_mentor.deactivate())
    return turn.reply("Protocol Omega is not currently active, sir.")


def _match_routine(turn):
    try:
        import routine_engine
        return routine_engine.match_voice_trigger(turn.lower)
    except Exception as e:
        print(f"[Routine Fast-Path Error] {e}")
        return None


def _reply_run_routine(turn, routine):
    try:
        import routine_engine
        print(f"[Fast-path] Matched routine: {routine['display_name']}")
        res = routine_engine.execute_routine(routine["name"])
        return turn.reply(res, speak=False)
    except Exception as e:
        print(f"[Routine Fast-Path Error] {e}")
        return None


def _reply_create_routine(turn, _match):
    try:
        import routine_engine
        res = routine_engine.create_routine_from_prompt(turn.prompt)
        if "error" in res:
            return turn.reply(f"I had difficulty compiling that routine, sir: {res['error']}")
        display = res.get("display_name", res.get("name", "Custom Routine"))
        return turn.reply(f"Routine '{display}' has been created and saved, sir. You can trigger it anytime by saying its name.")
    except Exception as e:
        return turn.reply(f"Failed to create routine, sir: {e}")


def _match_persona_switch(turn):
    return persona_engine.extract_persona_name(turn.lower)


def _reply_persona_switch(turn, target_p):
    persona_engine.switch_persona(target_p)
    p = persona_engine.get_active_persona()
    if target_p == 'friday':
        reply = f"F.R.I.D.A.Y. online and ready. What's the plan, {p.honorific}?"
    elif target_p == 'jarvis':
        reply = f"J.A.R.V.I.S. operational. At your service, {p.honorific}."
    else:
        reply = f"Alfred at your command, {p.get_title(USER_NAME)}."
    return turn.reply(reply)


def _reply_persona_menu(turn, _match):
    p = persona_engine.get_active_persona()
    available = ", ".join(persona_engine.get_persona_names())
    return turn.reply(f"Which persona would you like, {p.honorific}? Available options are: {available}.")


def _match_canned(turn):
    return _get_canned_response(turn.prompt)


def _reply_canned(turn, canned):
    print(f"[Instant-path] Canned response, no LLM needed.")
    return turn.reply(canned, save_memory=False)


# ═══ Room awareness: introductions and "who's here" ═══

_RELATIONS = (
    'best friend', 'girlfriend', 'boyfriend', 'grandmother', 'grandfather', 'grandma', 'grandpa',
    'brother', 'sister', 'friend', 'mom', 'mum', 'mother', 'dad', 'father', 'cousin', 'wife', 'husband',
    'roommate', 'flatmate', 'colleague', 'uncle', 'aunt', 'son', 'daughter', 'partner', 'classmate',
    'neighbour', 'neighbor', 'bhai', 'didi', 'mummy', 'papa', 'nephew', 'niece', 'teacher', 'boss',
)
_REL_ALT = '|'.join(re.escape(r) for r in sorted(_RELATIONS, key=len, reverse=True))
_RE_INTRO = re.compile(
    rf"\b(?:this is|this's|that's|that is|meet|say hi to|say hello to|here's|here is)\s+"
    rf"(?:my\s+)?(?:(?P<rel>{_REL_ALT})\s*,?\s*)?(?P<name>[a-z][a-z'-]{{1,20}})\b",
    re.IGNORECASE,
)
_RE_THEIR_NAME = re.compile(r"\b(?:his|her|their|the) name(?:'s| is)\s+(?P<name>[a-z][a-z'-]{1,20})\b", re.IGNORECASE)
_RE_FORGET_PERSON = re.compile(r"\bforget (?:about )?(?P<name>[a-z][a-z'-]{1,20})(?:'s)? face\b")
_NOT_NAMES = frozenset((
    'my', 'the', 'a', 'an', 'it', 'is', 'not', 'so', 'very', 'really', 'what', 'how', 'just', 'here',
    'there', 'him', 'her', 'them', 'me', 'you', 'alfred', 'jarvis', 'friday', 'and', 'who', 'one', 'guy',
))
_WHO_HERE_PHRASES = (
    "who's here", 'who is here', 'who is in the room', "who's in the room", 'who do you see',
    'do you see anyone', 'who came', 'who was here', 'who visited', 'who stopped by', 'anyone here',
    'who is with me', "who's with me", 'who all are here',
)


def _match_intro(turn):
    try:
        import room_awareness
        if not room_awareness.has_unintroduced_guest():
            return None
    except Exception:
        return None
    # Search the original text so we can see whether the name was capitalised
    m = _RE_INTRO.search(turn.prompt) or _RE_THEIR_NAME.search(turn.prompt)
    if not m:
        return None
    name = m.group('name')
    if name.lower() in _NOT_NAMES or name.lower() in _RELATIONS:
        return None
    # "this is great" is not an introduction: need a relation, "meet ...", or a capitalised name
    explicit = m.groupdict().get('rel') or re.match(r"(?i)(meet|say h)", m.group(0))
    if not explicit and not name[0].isupper() and m.re is _RE_INTRO:
        return None
    return m


def _reply_intro(turn, match):
    import room_awareness
    rel = (match.groupdict().get('rel') or '').lower()
    reply = room_awareness.introduce(match.group('name'), rel)
    return turn.reply(reply, save_memory=False) if reply else None


def _match_forget_person(turn):
    return _RE_FORGET_PERSON.search(turn.lower)


def _reply_forget_person(turn, match):
    import people_engine
    name = match.group('name').title()
    p = persona_engine.get_active_persona()
    if people_engine.forget_person(name):
        return turn.reply(f"Done, {p.honorific}. I've forgotten {name}'s face.", save_memory=False)
    return turn.reply(f"I don't have anyone called {name} on record, {p.honorific}.", save_memory=False)


_RE_KNOWN_FACTS = re.compile(
    r"^(?:what (?:all )?(?:do|did) (?:you|u) (?:know|remember|learn)(?: so far)? about me"
    r"|what (?:have you|you have) (?:learned|learnt|saved|stored) about me|(?:show|tell) me what you know about me"
    r"|mere baare? mein? kya (?:pata|yaad) hai(?: tumhe| aapko)?)$")
_RE_FORGET_FACT = re.compile(r"^(?:please )?forget (?:the fact )?(?:that |about |what i (?:said|told you) about )?(?P<what>.+)$")
_FACTS_SPOKEN = 4


def _match_known_facts(turn):
    return _RE_KNOWN_FACTS.match(turn.lower)


def _reply_known_facts(turn, _match):
    """Says the newest few and opens the full list, where each can be removed."""
    sir = persona_engine.get_active_persona().honorific
    facts = [f["fact"].rstrip(". ") for f in memory_engine.get_user_facts()]
    shared.push_facts(show=True)
    if not facts:
        return turn.reply(f"Nothing yet, {sir}. Tell me about yourself and I'll keep what matters.", save_memory=False)
    newest = facts[::-1][:_FACTS_SPOKEN]
    said = "; ".join(f[0].lower() + f[1:] if f[:2].istitle() else f for f in newest)
    more = f" And {len(facts) - len(newest)} more, on your screen." if len(facts) > len(newest) else ""
    return turn.reply(f"Here is what I have on you, {sir}: {said}.{more}", save_memory=False)


def _match_forget_fact(turn):
    m = _RE_FORGET_FACT.match(turn.lower)
    return fact_learner.find_fact(m.group("what")) if m else None  # no clear match: the agent asks


def _reply_forget_fact(turn, fact):
    memory_engine.delete_user_fact(fact["id"])
    shared.push_facts()
    sir = persona_engine.get_active_persona().honorific
    return turn.reply(f"Forgotten, {sir}: {fact['fact'].rstrip('. ')}.", save_memory=False)


def _reply_who_here(turn, _match):
    # The chat path's system prompt carries room_awareness.context_summary()
    return _chat_path(turn)


_PRELUDE_ROUTES = [
    (lambda turn: turn.lower in _TIME_QUERIES, _reply_current_time),
    # Before canned replies: "say hi to my brother Rohan" must not become a greeting
    (_match_intro, _reply_intro),
    (_match_forget_person, _reply_forget_person),
    (_match_known_facts, _reply_known_facts),
    (_match_forget_fact, _reply_forget_fact),
    (_contains_any(*_WHO_HERE_PHRASES), _reply_who_here),
    (_is_awaiting_study_confirmation, _reply_study_confirmation),
    # Stop first: "stop study mode" contains the start phrase "study mode"
    (_contains_any(*_STUDY_STOP_PHRASES), _reply_study_stop),
    (_contains_any(*_STUDY_START_PHRASES), _reply_study_start),
    (_match_routine, _reply_run_routine),
    (_starts_with_any(*_CREATE_ROUTINE_PREFIXES), _reply_create_routine),
    (_match_persona_switch, _reply_persona_switch),
    (_contains_any(*_PERSONA_MENU_PHRASES), _reply_persona_menu),
    (_match_canned, _reply_canned),
]


# ═══ Stage 2a: calendar fast paths (run before keyword shortcuts) ═══

_SCHEDULE_PREFIXES = ('schedule ', 'set up ', 'create meeting', 'create event', 'add meeting',
                      'add calendar event', 'add event', 'book a meeting', 'book meeting')
_RE_SCHEDULE_TIME_MARKERS = [re.compile(p, re.IGNORECASE) for p in (
    r'\btomorrow\b', r'\btoday\b', r'\byesterday\b',
    r'\b(?:on |next |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
    r'\b(?:on )?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}\b',
    r'\b(?:on )?\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b',
    r'\bin\s+\d+\s*(?:mins?|minutes?|hours?|hrs?|days?)\b',
    r'\bat\s+\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m|p\.m)?\b',
)]
_RE_SCHEDULE_VERB = re.compile(
    r'^(?:please\s+)?(?:schedule|set up|create|add|book)\s+(?:a |an )?(?:calendar )?(?:event|meeting|call|session|appointment)?\s*',
    re.IGNORECASE)
_RE_CAL_DATE = re.compile(
    r'\b(tomorrow|today|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
    r'(?:next|this)\s+(?:week|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|'
    r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:st|nd|rd|th)?|'
    r'\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|'
    r'\d{4}-\d{2}-\d{2})\b',
    re.IGNORECASE)
# Words suggesting the user is asking about plans / events / what's happening
_CAL_INTENT_SIGNALS = [
    'what', 'am i', 'do i', 'have i', 'any', 'plans', 'free', 'busy', 'check', 'show',
    'tell me', 'how does', 'look like', 'schedule', 'calendar', 'agenda', 'meeting',
    'meetings', 'event', 'events', 'appointment', 'appointments', 'happening', 'doing',
    'what about', 'how about', 'what is on', "what's on", 'whats on', 'got anything'
]
_GENERAL_CAL_TRIGGERS = [
    "what's on my calendar", "whats on my calendar", "what is on my calendar",
    "show calendar", "show my calendar", "check calendar", "check my calendar",
    "my schedule", "what's my schedule", "whats my schedule", "what is my schedule",
    "my meetings today", "what meetings do i have", "upcoming meetings",
    "upcoming events", "what do i have today", "show my events", "calendar events",
    "what are my plans", "any meetings today", "am i free today"
]
_WEEKLY_CAL_PREFIXES = ("my schedule this week", "calendar this week", "events this week",
                        "meetings this week", "what's my schedule this week")


def _reply_schedule_event(turn, _match):
    """'schedule a meeting with Rahul tomorrow at 4 pm' -> create_calendar_event."""
    lower = turn.lower
    starts = [m.start() for m in (p.search(lower) for p in _RE_SCHEDULE_TIME_MARKERS) if m]
    if not starts:
        return None
    split_idx = min(starts)
    time_part = lower[split_idx:].strip()
    clean_title = _RE_SCHEDULE_VERB.sub('', lower[:split_idx].strip()).strip()
    if clean_title.lower().startswith("with "):
        clean_title = clean_title[5:].strip()

    if not clean_title or clean_title in ['a', 'an', 'the', 'my']:
        event_title = "Meeting"
    elif any(clean_title.lower().startswith(w) for w in ['meeting', 'event', 'call', 'appointment']):
        event_title = clean_title.capitalize()
    else:
        event_title = f"Meeting with {clean_title.title()}"

    print(f"[Fast-path] Scheduling calendar event: '{event_title}' at '{time_part}'")
    tool_result = core_tools.execute_tool("create_calendar_event", {
        "title": event_title,
        "start_time": time_part
    })
    return turn.reply(tool_result)


_RE_FIRST_PERSON = re.compile(r"^(?:i|i'm|im|i've|ive|we|he|she|they)\b")
_RE_MY_STATEMENT = re.compile(r"^my \w+(?: \w+)? (?:is|are|was|starts?)\b")  # "my exam is tomorrow"


def _hinglish_dates(text: str) -> str:
    """'kal ka schedule' -> 'tomorrow ka schedule' ('kal' is yesterday only with a past marker)"""
    if re.search(r'\bkal\b', text):
        past = re.search(r'\b(?:beet\w*|gaya|guzar\w*|pehle|tha|thi|the)\b', text)
        text = re.sub(r'\bkal\b', 'yesterday' if past else 'tomorrow', text)
    return text


_CAL_STRONG_SIGNALS = ('schedule', 'calendar', 'agenda', 'meeting', 'event', 'appointment', 'plans', 'free', 'busy',
                       "what's on", 'whats on', 'what is on', 'am i doing', 'do i have', 'got anything')
_RE_PAST_OR_MARKET = re.compile(r"\b(?:stock|shares?|trading|price|market|nifty|sensex|did i|last (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b")


def _match_calendar_date(turn):
    """Check the calendar first whenever a date is mentioned with calendar-ish intent."""
    if _detect_tool_shortcut(turn.lower) or _match_stock_quote(turn) or _match_stock_forecast(turn):
        return None  # "what's the weather today" is about the weather, not the calendar
    text = _hinglish_dates(turn.lower)
    date_match = _RE_CAL_DATE.search(text)
    # a short utterance only counts as a query when it isn't a statement about the speaker ("I skipped breakfast today")
    short_query = len(text.split()) <= 4 and not _RE_FIRST_PERSON.match(text)
    has_cal_intent = any(sig in text for sig in _CAL_INTENT_SIGNALS) or short_query
    if not (date_match and has_cal_intent):
        return None
    # "how is reliance stock doing today", "what did i have for dinner last tuesday": a date
    # word plus a vague "what/doing" is not a calendar question. Longer sentences need a real
    # calendar word; the agent (which has the calendar tools) takes the rest.
    if len(text.split()) > 6 and not any(sig in text for sig in _CAL_STRONG_SIGNALS):
        return None
    if _RE_PAST_OR_MARKET.search(text):
        return None
    if _RE_MY_STATEMENT.match(text) and not any(sig in text for sig in _CAL_STRONG_SIGNALS):
        return None  # he is being told something, not asked
    return date_match


def _reply_calendar_date(turn, date_match):
    target_date_str = date_match.group(1).strip()
    print(f"[Fast-path] Calendar date inquiry detected for '{target_date_str}'")
    if "week" in target_date_str.lower():
        tool_result = core_tools.execute_tool("get_calendar_events", {"days": 7})
    else:
        tool_result = core_tools.execute_tool("get_calendar_events", {"query_date": target_date_str})
    return turn.reply(tool_result)


def _matches_trigger_phrase(triggers):
    """Prompt equals a trigger (ignoring end punctuation) or starts with one."""
    return lambda turn: any(st == turn.lower.rstrip("?!., ") or turn.lower.startswith(st) for st in triggers)


def _reply_calendar_today(turn, _match):
    print("[Fast-path] General calendar schedule requested")
    return turn.reply(core_tools.execute_tool("get_calendar_events", {"query_date": "today"}))


def _reply_calendar_week(turn, _match):
    print("[Fast-path] Weekly calendar schedule requested")
    return turn.reply(core_tools.execute_tool("get_calendar_events", {"days": 7}))


_CALENDAR_ROUTES = [
    (_starts_with_any(*_SCHEDULE_PREFIXES), _reply_schedule_event),
    (_match_calendar_date, _reply_calendar_date),
    (_matches_trigger_phrase(_GENERAL_CAL_TRIGGERS), _reply_calendar_today),
    (_starts_with_any(*_WEEKLY_CAL_PREFIXES), _reply_calendar_week),
]


# ═══ Stage 3: keyword tool shortcuts ═══

_RE_NEWS_ABOUT = re.compile(
    r"\b(?:news|headlines|updates?|happening|going on)\s+(?:on|about|from|in|at|for|of|regarding|with|around|related to)\s+(?:the\s+)?(.+)$")
_RE_NEWS_BEFORE = re.compile(r"^(.+?)\s+(?:news|headlines)\b")
_RE_NEWS_LEAD = re.compile(
    r"^(?:(?:hey|ok|okay|so|please|can you|could you|will you|tell me|give me|show me|read me|get me|fetch|"
    r"what(?:'s| is| are)?|whats|is there|are there|do you have|have you got|got|any|some|the|me|"
    r"today'?s|todays|latest|recent|new|top|breaking|current|more|about|on)\s+)+")
_RE_NEWS_TAIL = re.compile(r"\s+(?:today|now|right now|please|lately|recently|this (?:week|morning|evening)|sir|for me|there)$")
_NEWS_NOT_A_TOPIC = {"", "the", "world", "the world", "any", "some", "new", "latest", "today", "it", "me", "that", "this",
                     "what", "whats", "what's", "the latest", "good", "bad", "big", "your", "my"}


def _news_topic(lower: str) -> str:
    """What the news should be about: "any news on chikkamagaluru" -> "chikkamagaluru",
    "latest tech news" -> "tech", "what's the news today" -> "world"."""
    text = lower.strip().rstrip("?.! ")
    m = _RE_NEWS_ABOUT.search(text)
    topic = m.group(1) if m else ""
    if not topic:
        m = _RE_NEWS_BEFORE.search(text)
        topic = m.group(1) if m else ""
    for _ in range(3):
        cleaned = _RE_NEWS_TAIL.sub("", _RE_NEWS_LEAD.sub("", topic + " ").strip()).strip()
        if cleaned == topic:
            break
        topic = cleaned
    topic = topic.strip(" ,.'\"")
    return "world" if topic in _NEWS_NOT_A_TOPIC else topic


_RE_NOT_A_REPORT = re.compile(r"^(?:why|what|how|who|when|where|is|are|can|will|should|explained|opinion|analysis|watch|live|photos?|video|quiz)\b|takeaways|\?$",
                              re.IGNORECASE)


def _spoken_news(label: str, items: list, persona) -> str:
    """
    The top stories as he would say them: the real headlines, newest first, nothing added.

    A model used to paraphrase these. It read well and was wrong: in testing it attached
    "the government is investigating" to a factory accident and merged two separate accidents
    into one. For news, the headline as published is the only wording known to be true, so
    it is spoken as written. Explainers, opinion pieces and question headlines are passed over
    when there are enough plain reports.
    """
    h = persona.honorific
    where = "" if label == "world" else f" in {label}" if label in ("technology", "science", "business", "health", "sports", "entertainment") else f" from {label}"
    reports = [it for it in items if not _RE_NOT_A_REPORT.search(it["title"].strip())]
    chosen = (reports if len(reports) >= 2 else items)[:3]
    said = [re.sub(r"\s*[|]\s*", ", ", it["title"]).strip().rstrip(".") for it in chosen]
    # "Chikkamagaluru: woman killed..." right after "from Chikkamagaluru" says the place twice
    said = [re.sub(rf"^{re.escape(label)}\s*:\s*", "", t, flags=re.IGNORECASE) for t in said]
    said = [t[:1].upper() + t[1:] for t in said if t]
    age = chosen[0].get("age") or ""
    lead = f"The latest{where}, {h}" + (f", from {age}" if age else "") + f": {said[0]}."
    if len(said) > 1:
        lead += f" Also: {said[1]}."
    if len(said) > 2:
        lead += f" And: {said[2]}."
    return lead


def _reply_news(turn: _Turn):
    """News on what was actually asked about, newest first, spoken as sentences."""
    topic = _news_topic(turn.lower)
    print(f"[Fast-path] News about: {topic!r}")
    persona = persona_engine.get_active_persona()
    # Through the tool layer like every other tool call, then spoken from its numbered list
    text = str(core_tools.execute_tool("get_news", {"topic": topic}))
    _safe_print(f"       Result: {text}")
    if text.startswith("Failed to fetch news"):
        return turn.reply(f"I couldn't reach the news feed just now, {persona.honorific}.", save_memory=False)
    if text.startswith("No recent news found"):
        return turn.reply(f"I found nothing recent on {topic}, {persona.honorific}.", save_memory=False)
    heading, _, body = text.partition("\n")
    m = re.match(r"Latest news on (.+?) \(newest first\):", heading)
    label = m.group(1) if m else "world"
    items = []
    for line in body.splitlines():
        lm = re.match(r"\d+\.\s+(.*?)(?:\s+\(([^()]*)\))?$", line.strip())
        if lm and lm.group(1):
            age = (lm.group(2) or "").split(", ")[-1]
            items.append({"title": lm.group(1), "age": age if re.search(r"ago|yesterday", age) else ""})
    if not items:
        return turn.reply(f"Here's what I found, {persona.honorific}. {text}")
    return turn.reply(_spoken_news(label, items, persona))


_RE_WEATHER_PLACE = re.compile(
    r"\b(?:in|at|for|of)\s+((?!the\b|my\b|here\b|this\b|today\b|tomorrow\b)[a-z][a-z .'-]{1,40}?)"
    r"(?:\s+(?:right now|now|today|tonight|tomorrow|currently|this (?:week|weekend|evening|morning|afternoon)|like))*[?.! ]*$")


_RE_WTTR = re.compile(r"^(?P<place>[^:]+):\s*(?P<sky>[^,]+?)\s*,\s*\+?(?P<temp>-?\d+)°C,\s*feels like\s*\+?(?P<feels>-?\d+)°C,\s*humidity\s*(?P<hum>\d+)%")


def _spoken_shortcut(tool: str, result: str) -> str:
    """One natural sentence for the tools whose raw output is short and factual."""
    honorific = persona_engine.get_active_persona().honorific
    m = _RE_WTTR.match(result) if tool == 'check_weather' else None
    if m:
        place = m.group('place').strip().title()
        feels = "" if m.group('feels') == m.group('temp') else f", though it feels like {m.group('feels')}"
        return f"It's {m.group('temp')} degrees and {m.group('sky').strip().lower()} in {place}{feels}, {honorific}. Humidity is {m.group('hum')} percent."
    if "\n" not in result and len(result) <= 140:
        return result  # already a sentence ("Battery is at 59%, on battery, ...")
    return f"Here's what I found, {honorific}. {result}"


def _route_tool_shortcut(turn: _Turn):
    """Obvious single-tool keyword (weather, news, battery...): run it, no LLM."""
    shortcut_tool = _detect_tool_shortcut(turn.prompt)
    if not shortcut_tool:
        return None
    print(f"[Fast-path] Detected tool shortcut: {shortcut_tool}")
    if shortcut_tool == 'get_news':
        return _reply_news(turn)
    kwargs = {}
    if shortcut_tool == 'check_weather':
        place = _RE_WEATHER_PLACE.search(turn.lower)
        if place:
            kwargs = {"city": place.group(1).strip().title()}  # "weather in bengaluru", not the home city
    tool_result = core_tools.execute_tool(shortcut_tool, kwargs)
    _safe_print(f"       Result: {tool_result}")
    return turn.reply(_spoken_shortcut(shortcut_tool, str(tool_result)))


# ═══ Stage 2b: regex / keyword fast paths (run after keyword shortcuts) ═══

# -- Apps and music --

_RE_MUSIC_FILLER = re.compile(r'^(you know what|can you|could you|please|i want to|wanna|yo|hey)\s+')
_DAILY_ROTATION_TRIGGERS = [
    'listen everyday', 'listen every day', 'listen to everyday', 'listen to every day',
    'listen more', 'listen to more', 'listen to most', 'listen most',
    'what i listen', 'songs that i listen', 'music that i listen',
    'my usual songs', 'my usual music', 'my favorites', 'my favorite songs',
    'my favorite music', 'my daily songs', 'my daily music', 'songs i listen to',
    'music i listen to', 'my rotation', 'daily rotation', 'what i like to listen',
    'my top tracks', 'my spotify playlist', 'play my music', 'play my songs',
    'what i listen to', 'songs i listen everyday',
    # Hindi & Hinglish daily rotation triggers
    'mera gaana', 'mera gana', 'mere gaane', 'mere gane',
    'jo mai sunta hu', 'jo main sunta hoon', 'jo roz sunta hu',
    'mera favorite gaana', 'mera favourite gaana', 'favourite gana', 'favorite gaana',
    'apna gaana', 'daily gaane'
]
_HINDI_PLAY_SUFFIXES = [' chalao', ' bajao', ' sunao', ' lagao']
_HINDI_PLAY_PREFIXES = ['gaana chalao ', 'gana chalao ', 'gaana bajao ', 'gana bajao ', 'gaane bajao ', 'gaana sunao ']
_RE_HINDI_SONG_WORDS = re.compile(r'\b(ke gaane|ke songs|ka gaana|ka song|song|songs|gaana|gana)\b')
_GENERIC_MUSIC_TERMS = {
    'some song', 'some songs', 'a song', 'music', 'some music',
    'something', 'something good', 'good music', 'tunes', 'some tunes',
    'random song', 'random music', 'song', 'songs', 'anything',
    'gaana', 'gana', 'gaane', 'kuch gana'
}


def _music_text(turn) -> str:
    """The prompt with conversational filler ("can you", "please"...) stripped."""
    return _RE_MUSIC_FILLER.sub('', turn.lower).strip()


def _route_laptop(turn):
    """Closing, opening, arranging, finding and checking things on the laptop: done at once, no model."""
    try:
        action = laptop_commands.match(turn.lower)
        if action is None:
            return None
        print("[Fast-path] Laptop command")
        return turn.reply(action(), save_memory=False)
    except Exception as e:
        print(f"[Fast-path] Laptop command failed, leaving it to the agent: {e}")
        return None


# Asking for something to be done or looked up, as opposed to chatting about computers
_RE_PC_REQUEST = re.compile(
    r"^(?:what|which|why|where|when|how (?:many|much|big|old|long|is|are|come)|is|are|does|do i|did|has|have|can i|show|tell|give|let'?s|go|"
    r"open|close|run|start|stop|kill|end|install|uninstall|update|upgrade|remove|delete|find|locate|search|look|check|see|read|list|count|compare|"
    r"make|create|write|add|edit|change|replace|fix|debug|test|build|compile|deploy|commit|push|pull|clone|merge|move|copy|rename|organi[sz]e|sort|clean|clear|"
    r"free|empty|snap|zip|unzip|extract|compress|convert|download|click|press|type|paste|select|scroll|fill|switch|minimi[sz]e|maximi[sz]e|put|take|turn|set|get|bring|"
    r"summari[sz]e|explain (?:this|that|the|my)|analy[sz]e|use|try|save|undo|restart|launch|execute|ping|scan|monitor)\b")
_RE_PC_THEORY = re.compile(r"^(?:what(?:'s| is| are) (?:an? |the difference |the meaning )?[\w ]{1,24}$|what does \w+ (?:mean|stand for)|how (?:do|does|to|can)\b|who (?:made|invented|created)|explain (?!this|that|the|my))")


def _route_pc_work(turn):
    """Real work on the laptop goes straight to the agent with the tools for it. Keyword shortcuts used to
    get there first: "check for windows updates" read out a district health score."""
    if not _native_agent_enabled():
        return None
    text = _RE_POLITE_LEAD.sub("", turn.lower)
    import agent_brain
    if not _RE_PC_REQUEST.match(text) or not agent_brain.is_pc_work(turn.prompt):
        return None
    if _RE_PC_THEORY.match(text) and not re.search(r"\b(?:my|this|that)\b", text):
        return None              # "what is git": a question about the subject, not this laptop
    if len(text.split()) <= 6 and (_contains_any(*commands.GIT_STATUS_TRIGGERS, 'git status', 'project status', *commands.SECRET_SCAN_TRIGGERS,
                                                 *commands.WORKSPACE_CLEAN_TRIGGERS)(turn) or _match_screenshot(text)):
        return None              # one tool settles these already
    print("[Router] Laptop work, going to the agent.")
    return _agent_path(turn)


def _reply_launch_app(turn, _match):
    """'open X' that the laptop commands didn't recognise, and the compound 'open X and play Y'."""
    rest = turn.lower.split(" ", 1)[1].strip("., ")
    if " and play " in rest:
        app_part, song_part = rest.split(" and play ", 1)
        app_part = app_part.strip()
        song_part = song_part.strip()
        print(f"[Fast-path] Compound command: open '{app_part}' + play '{song_part}'")
        opened = str(core_tools.execute_tool("launch_application", {"app_name": app_part}))
        core_tools.execute_tool("play_music", {"song_query": song_part})
        if opened.startswith(("Error", "CONFIRMATION")):
            return turn.reply(f"Playing {song_part}, sir. {laptop_commands._spoken(opened)}")
        return turn.reply(f"Opening {app_part} and playing {song_part} for you, sir.")
    print(f"[Fast-path] Detected app launch: {rest}")
    if _native_agent_enabled() and (len(rest.split()) > 3 or not turn.lower.startswith("open ")):
        return None      # "start explaining", "open terminal and run the server": not the name of an app
    opened = str(core_tools.execute_tool("launch_application", {"app_name": rest}))
    # This used to say "Opening X" whatever happened, even when there was no such app
    return turn.reply(laptop_commands._spoken(opened))


def _play_daily_rotation(turn, log_line: str):
    print(log_line)
    return turn.reply(core_tools.execute_tool("play_user_daily_rotation", {}))


def _match_daily_rotation(turn):
    music_text = _music_text(turn)
    return any(trigger in music_text for trigger in _DAILY_ROTATION_TRIGGERS)


def _reply_daily_rotation(turn, _match):
    return _play_daily_rotation(turn, f"[Fast-path] User personalized daily rotation request detected: '{_music_text(turn)}'")


def _match_hindi_play(turn):
    """'savan barse chalao' / 'gaana bajao alfaaz' -> the song query, else None."""
    music_text = _music_text(turn)
    for suffix in _HINDI_PLAY_SUFFIXES:
        if music_text.endswith(suffix):
            return music_text[:-len(suffix)].strip()
    for prefix in _HINDI_PLAY_PREFIXES:
        if music_text.startswith(prefix):
            return music_text[len(prefix):].strip()
    return None


def _reply_hindi_play(turn, hindi_query):
    clean_q = _RE_HINDI_SONG_WORDS.sub('', hindi_query).strip()
    if (not clean_q or any(trigger in clean_q for trigger in _DAILY_ROTATION_TRIGGERS)
            or clean_q in ['mera', 'mere', 'kuch', 'koi', 'acha', 'accha']):
        return _play_daily_rotation(turn, f"[Fast-path] Hindi daily rotation request: '{_music_text(turn)}'")
    honorific = persona_engine.get_active_persona().honorific
    print(f"[Fast-path] Hindi music play request: '{clean_q}'")
    core_tools.execute_tool("play_music", {"song_query": clean_q})
    return turn.reply(f"Playing {clean_q} on Spotify, {honorific}.")


def _match_play(turn):
    return _music_text(turn).startswith("play ") or turn.lower.startswith("play ")


def _reply_play(turn, _match):
    music_text = _music_text(turn)
    source = music_text if music_text.startswith("play ") else turn.lower
    song_query = source.split(" ", 1)[1].strip("., ")
    if any(trigger in song_query for trigger in _DAILY_ROTATION_TRIGGERS):
        return _play_daily_rotation(turn, f"[Fast-path] Daily rotation request via play: '{song_query}'")

    honorific = persona_engine.get_active_persona().honorific
    kind, wanted = core_tools.interpret_music_request(song_query)
    if kind == "generic" or song_query.lower() in _GENERIC_MUSIC_TERMS:
        print(f"[Fast-path] Generic music request detected: '{song_query}' -> playing mood/curated music")
        core_tools.execute_tool("play_music_by_mood", {})
        return turn.reply(f"Right away, {honorific}. Playing some music for you.")
    print(f"[Fast-path] Detected music request: {wanted}")
    core_tools.execute_tool("play_music", {"song_query": wanted})
    return turn.reply(f"Playing {wanted} for you, {honorific}.")


_SPOTIFY_NOW_PLAYING = ['what am i playing', 'what\'s playing', 'whats playing', 'what am i listening', 'currently playing', 'now playing', 'what song is this', 'which song', 'on spotify', 'kaun sa gaana hai', 'kya chal raha hai']
_SPOTIFY_PAUSE = ['pause music', 'pause spotify', 'pause the music', 'stop music', 'stop spotify', 'stop the music', 'pause playback', 'pause', 'gaana band karo', 'gaana pause karo', 'gana band karo', 'gaane band karo', 'band karo']
_SPOTIFY_RESUME = ['resume music', 'resume spotify', 'resume the music', 'continue music', 'continue playing', 'unpause', 'resume playback', 'resume', 'gaana shuru karo', 'gaana chalu karo', 'chalu karo']
_SPOTIFY_SKIP = ['skip', 'next song', 'next track', 'skip song', 'skip track', 'skip this', 'play next', 'agla gaana', 'next gaana', 'gaana badlo']
_SPOTIFY_PREVIOUS = ['previous song', 'previous track', 'go back', 'last song', 'play previous', 'previous', 'pichla gaana', 'piche karo']


# One-word controls only count as the command itself ("pause", "skip it"), never
# mid-sentence ("update my resume", "take a pause and think", "meeting chalu karo").
_CONTROL_FILLERS = {'it', 'this', 'that', 'now', 'please', 'one', 'song', 'track', 'music', 'again', 'sir'}
_BARE_SPOTIFY_TRIGGERS = {'pause', 'resume', 'unpause', 'skip', 'previous', 'go back', 'band karo', 'chalu karo'}


def _spotify_trigger(phrases):
    def matcher(turn):
        text = _music_text(turn)
        for p in phrases:
            if p not in _BARE_SPOTIFY_TRIGGERS:
                if p in turn.lower:
                    return True
            elif text == p or (text.startswith(p + ' ') and len(text.split()) <= len(p.split()) + 1
                               and text.split()[-1] in _CONTROL_FILLERS):
                return True
        return False
    return matcher


def _spotify_control(tool_name: str, log_name: str, speech: str = None):
    """Handler for a Spotify control; speaks the tool result when no speech is given."""
    def handler(turn, _match):
        print(f"[Fast-path] Spotify: {log_name}")
        tool_result = core_tools.execute_tool(tool_name, {})
        return turn.reply(speech if speech is not None else tool_result)
    return handler


# -- Messaging, status and reminders --

def _match_whatsapp(turn):
    lower = turn.lower
    return "whatsapp" in lower or ("message" in lower and ("to " in lower or "mom" in lower or "dad" in lower))


def _reply_whatsapp(turn, _match):
    match = _RE_WHATSAPP.search(turn.lower) or _RE_WHATSAPP_SIMPLE.search(turn.lower)
    if not match:
        return None
    contact = match.group(1).strip("., ")
    message = match.group(2).strip()
    print(f"[Fast-path] WhatsApp to '{contact}': '{message}'")
    return turn.reply(core_tools.execute_tool("send_whatsapp", {"contact_name": contact, "message": message}))


_STATUS_TRIGGERS = [
    "what's my status", "whats my status", "what is my status", "status report",
    "system status", "give me a status update", "status update", "how are things",
    "brief me on my status", "current status", "what is the status", "status please"
]
_LIST_REMINDER_PREFIXES = ('list reminders', 'show reminders', 'what are my reminders', 'my reminders',
                           'my tasks', 'list tasks', 'show tasks', 'what are my tasks')
_GENERAL_REMINDER_PREFIXES = ["remind me to ", "remind me about ", "add task ", "add reminder "]


_NUM_WORDS = {
    'a': 1, 'an': 1, 'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7,
    'eight': 8, 'nine': 9, 'ten': 10, 'fifteen': 15, 'twenty': 20, 'thirty': 30, 'forty five': 45,
    'forty-five': 45, 'sixty': 60,
}
_RE_NUM_WORD_UNIT = re.compile(
    r'\b(' + '|'.join(sorted(map(re.escape, _NUM_WORDS), key=len, reverse=True)) + r')\s+(?=(?:mins?|minutes?|hours?|hrs?)\b)',
    re.IGNORECASE)


def _normalise_amounts(text: str) -> str:
    """'in an hour' -> 'in 1 hour', 'in ten minutes' -> 'in 10 minutes', 'half an hour' -> '30 minutes'.
    Only words directly before a time unit are converted, so the reminder topic is left alone."""
    text = re.sub(r'\bhalf an hour\b|\bhalf hour\b|\badha ghanta\b', '30 minutes', text, flags=re.IGNORECASE)
    return _RE_NUM_WORD_UNIT.sub(lambda m: f"{_NUM_WORDS[m.group(1).lower()]} ", text)


def _timed_reminder_patterns(unit: str):
    """'remind me to X in N <unit>', 'remind me in N <unit> to X', and 'set a reminder' forms."""
    return [re.compile(p, re.IGNORECASE) for p in (
        rf'remind me (?:to|about)?\s+(.+?)\s+in\s+(\d+)\s*{unit}',
        rf'remind me in\s+(\d+)\s*{unit}\s*(?:to|about)?\s+(.+)',
        rf'set (?:a )?reminder (?:for|to|about)?\s*(.+?)\s+in\s+(\d+)\s*{unit}',
        rf'set (?:a )?reminder in\s+(\d+)\s*{unit}\s*(?:for|to|about)?\s*(.+)',
        # Hinglish: "5 minute mein yaad dilana paani peena hai" / "yaad dilana paani peena 5 minute baad"
        rf'(\d+)\s*{unit}\s*(?:mein|me|baad)\s*(?:mujhe\s+)?yaad\s+dila(?:na|o|dena)\s+(.+)',
        rf'yaad\s+dila(?:na|o|dena)\s+(.+?)\s+(\d+)\s*{unit}\s*(?:mein|me|baad)',
    )]


_RE_REMIND_MINUTES = _timed_reminder_patterns(r'(?:mins?|minutes?|minute|m\b)')
_RE_REMIND_HOURS = _timed_reminder_patterns(r'(?:hours?|hrs?|ghant[ea]|h\b)')


def _match_first(patterns):
    def matcher(turn):
        text = _normalise_amounts(turn.lower)
        for pattern in patterns:
            match = pattern.search(text)
            if match:
                return match
        return None
    return matcher


def _reminder_amount_and_topic(match):
    groups = match.groups()
    if groups[0].isdigit():
        return int(groups[0]), groups[1].strip("., ")
    return int(groups[1]), groups[0].strip("., ")


def _reply_status(turn, _match):
    print("[Fast-path] Status briefing requested")
    return turn.reply(get_status_report())


def _reply_remind_minutes(turn, match):
    minutes, topic = _reminder_amount_and_topic(match)
    print(f"[Fast-path] Setting dynamic reminder: '{topic}' in {minutes} min")
    core_tools.execute_tool("set_dynamic_reminder", {"minutes": minutes, "topic": topic})
    return turn.reply(f"Right away, sir. I will remind you to {topic} in {minutes} minutes.")


def _reply_remind_hours(turn, match):
    hours, topic = _reminder_amount_and_topic(match)
    print(f"[Fast-path] Setting dynamic reminder: '{topic}' in {hours} hour(s)")
    core_tools.execute_tool("set_dynamic_reminder", {"minutes": hours * 60, "topic": topic})
    return turn.reply(f"Certainly, sir. I have scheduled a reminder for {hours} hour{'s' if hours > 1 else ''} from now to {topic}.")


def _reply_add_task(turn, _match):
    """'remind me to buy groceries' / 'add task finish homework' (no time given)."""
    for prefix in _GENERAL_REMINDER_PREFIXES:
        if turn.lower.startswith(prefix):
            topic = turn.lower[len(prefix):].strip("., ")
            if topic:
                print(f"[Fast-path] Adding general task: '{topic}'")
                core_tools.execute_tool("add_reminder", {"task": topic})
                return turn.reply(f"Understood, sir. I have added '{topic}' to your task list.")
    return None


# -- HUD views (globe, smart mirror) --

_GLOBE_SHOW_TRIGGERS = ['show me the world', 'show the world', 'show globe', 'open globe',
                        'world view', 'show map', 'earthquake map', 'global view',
                        'show earth', 'open the globe', 'tell me about the world']
_GLOBE_HIDE_TRIGGERS = ['hide globe', 'close globe', 'hide map', 'close map', 'back to chat']
_MIRROR_SHOW_TRIGGERS = ['smart mirror', 'mirror mode', 'activate mirror', 'turn on mirror']
_MIRROR_HIDE_TRIGGERS = ['exit mirror', 'close mirror', 'disable mirror', 'turn off mirror', 'normal mode']


def _hud_toggle(push_name: str, visible: bool, log_name: str, speech: str):
    def handler(turn, _match):
        print(f"[Fast-path] {log_name} view → {'SHOW' if visible else 'HIDE'}")
        getattr(shared, push_name)(visible)
        return turn.reply(speech)
    return handler


# -- OS and developer controls --

def _match_screenshot(text: str):
    return re.match(r"^(?:(?:take|grab|capture|get)(?: me)? )?(?:a |another |the )?screen ?shot(?: of (?:my|the|this) screen)?$", text)


_OS_FAST_PATHS = {
    'lock my pc': ('lock_pc', {}), 'lock the pc': ('lock_pc', {}), 'lock computer': ('lock_pc', {}), 'lock my computer': ('lock_pc', {}),
    'go to sleep': ('sleep_pc', {}), 'sleep mode': ('sleep_pc', {}), 'put pc to sleep': ('sleep_pc', {}),
    'cancel shutdown': ('cancel_shutdown', {}), 'stop shutdown': ('cancel_shutdown', {}),
}
_TOGGLE_OFF_WORDS = ['off', 'disable', 'turn off', 'disconnect']


def _match_os_control(turn):
    if _match_screenshot(_RE_POLITE_LEAD.sub("", turn.lower)) or "take a screenshot" in turn.lower:
        return 'take_screenshot', {}
    for trigger, tool_call in _OS_FAST_PATHS.items():
        if trigger in turn.lower:
            return tool_call
    return None


def _reply_os_control(turn, tool_call):
    tool_name, kwargs = tool_call
    print(f"[Fast-path] OS Control: {tool_name}")
    return turn.reply(f"Done, sir. {core_tools.execute_tool(tool_name, kwargs)}")


def _named_repo_in(lower: str) -> str:
    """Name of a known git repository mentioned in the prompt, or ''."""
    try:
        from tools import developer_tools
        for rname in developer_tools.discover_git_repositories():
            if rname in lower and rname != "jarvis":
                return rname
    except Exception:
        pass
    return ""


def _reply_git_status(turn, _match):
    print("[Fast-path] Git Status Diff")
    lower = turn.lower
    if any(w in lower for w in ['all projects', 'every project', 'all repos', 'all repo']):
        target_project = "all"
    elif any(w in lower for w in ['list projects', 'which projects', 'what projects', 'show projects']):
        target_project = "list"
    else:
        target_project = _named_repo_in(lower)
    tool_result = core_tools.execute_tool("git_status_diff", {"repo_path": target_project} if target_project else {})
    return turn.reply(f"{tool_result}")


def _repo_tool(tool_name: str, arg_name: str, log_name: str):
    """Developer tool scoped to a repo named in the prompt (or the default)."""
    def handler(turn, _match):
        print(f"[Fast-path] {log_name}")
        target = _named_repo_in(turn.lower)
        tool_result = core_tools.execute_tool(tool_name, {arg_name: target} if target else {})
        return turn.reply(f"{tool_result}")
    return handler


def _reply_meeting(action: str):
    def handler(turn, _match):
        print(f"[Fast-path] {action.capitalize()} Meeting Mode")
        return turn.reply(f"{core_tools.execute_tool('meeting_notetaker', {'action': action})}")
    return handler


def _reply_chief_of_staff(turn, _match):
    print("[Fast-path] Chief of Staff Executive Dossier")
    import chief_of_staff
    return turn.reply(chief_of_staff.get_spoken_chief_of_staff_briefing())


def _reply_agenda(turn, _match):
    print("[Fast-path] Chief of Staff Agenda")
    import chief_of_staff
    return turn.reply(chief_of_staff.get_quick_agenda("today"))


def _reply_email_triage(turn, _match):
    print("[Fast-path] Email Inbox Triage")
    from tools import email_tools
    return turn.reply(email_tools.triage_inbox(max_count=5))


def _reply_brightness(turn, match):
    level = match.group(1)
    print(f"[Fast-path] Set brightness to {level}")
    return turn.reply(f"Right away, sir. {core_tools.execute_tool('set_brightness', {'level': level})}")


def _match_radio(name: str):
    # Any mention used to switch it on: "is my wifi slow" turned the Wi-Fi on
    pattern = re.compile(rf"\b(?:turn|switch|enable|disable|toggle|disconnect|connect|start|stop)\b.*\b{name}\b|\b{name}\b.*\b(?:on|off|band|chalu|bandh)\b")
    return lambda turn: pattern.search(turn.lower)


def _radio_toggle(tool_name: str, log_name: str):
    def handler(turn, _match):
        action = 'disable' if any(w in turn.lower for w in _TOGGLE_OFF_WORDS) else 'enable'
        print(f"[Fast-path] {log_name}: {action}")
        return turn.reply(f"Done, sir. {core_tools.execute_tool(tool_name, {'action': action})}")
    return handler


def _browser_tab(tool_name: str, log_name: str):
    def handler(turn, match):
        title = match.group(1).strip()
        print(f"[Fast-path] {log_name} tab: '{title}'")
        return turn.reply(f"Done, sir. {core_tools.execute_tool(tool_name, {'title': title})}")
    return handler


# -- OSINT, market and research --

_STOCK_FORECAST_PREFIXES = ('predict stock ', 'forecast stock ', 'forecast ', 'predict share ')
_STOCK_QUOTE_PREFIXES = ('stock price of ', 'price of ', 'quote for ', 'stock quote ')
_FACE_SEARCH_PREFIXES = ('face search', 'reverse face search')
_RE_FACE_IMAGE_PATH = re.compile(r'(?:path|file|image|photo)?\s*[:=]?\s*([a-zA-Z]:[\\/][^\s"]+\.(?:jpg|jpeg|png|webp))')
_WEB_SEARCH_PREFIXES = ("search ", "google ", "look up ")
_SCHOLAR_MARKERS = ["in my library", "from my library", "in my notes", "from my notes", "in my textbook",
                    "from my textbook", "search library for ", "query library for "]
_DEEP_RESEARCH_PREFIXES = [
    "deep research on ", "deep research ", "conduct deep research on ", "conduct research on ",
    "run deep research on ", "run a deep research on ", "research deeply ", "deep dive on ",
    "deep dive into ", "investigate deeply ", "swarm research on ", "swarm research "
]
_SELF_REFS = ['yourself', 'you', 'alfred', 'your name', 'your job', 'your purpose',
              ' my ', 'my ', ' me ', 'me?', 'about me', ' i ']


def _reply_instagram(turn, match):
    username = match.group(1).strip()
    print(f"[Fast-path] Instagram check for: '@{username}'")
    tool_result = core_tools.execute_tool("fetch_instagram_posts", {"username": username})
    return turn.reply(f"Here is the latest from Instagram, sir.\n{tool_result}")


def _match_stock_forecast(turn):
    return (any(t in turn.lower for t in commands.STOCK_FORECAST_TRIGGERS)
            or turn.lower.startswith(_STOCK_FORECAST_PREFIXES))


def _reply_stock_forecast(turn, _match):
    lower = turn.lower
    clean_target = lower
    for trig in commands.STOCK_FORECAST_TRIGGERS + ['predict stock', 'forecast stock', 'forecast', 'predict share', 'chronos']:
        clean_target = clean_target.replace(trig, '')
    clean_target = re.sub(r'\b(for|of|the|price|share|stock|in|days|next)\b', ' ', clean_target).strip()
    days_match = re.search(r'\b(\d+)\s*(?:days|day)\b', lower)
    days = int(days_match.group(1)) if days_match else 14
    clean_target = re.sub(r'\b\d+\b', '', clean_target).strip() or "NIFTY"
    print(f"[Fast-path] Stock Forecast (Amazon Chronos) for: '{clean_target}' ({days} days)")
    turn.say(f"Analyzing {clean_target} using Amazon Chronos probabilistic market models, sir.")
    return turn.reply(core_tools.execute_tool("forecast_stock", {"symbol": clean_target, "days": days}))


def _match_stock_quote(turn):
    return (any(t in turn.lower for t in commands.STOCK_QUOTE_TRIGGERS)
            or turn.lower.startswith(_STOCK_QUOTE_PREFIXES))


def _reply_stock_quote(turn, _match):
    clean_sym = turn.lower
    for trig in commands.STOCK_QUOTE_TRIGGERS + ['stock price of', 'price of', 'quote for', 'stock quote', 'price', 'share', 'stock']:
        clean_sym = clean_sym.replace(trig, '')
    clean_sym = re.sub(r'\b(for|of|the|what is|how is|check|batao|kya hai|ka)\b', ' ', clean_sym).strip() or "NIFTY"
    print(f"[Fast-path] Stock Quote for: '{clean_sym}'")
    return turn.reply(core_tools.execute_tool("get_stock_quote", {"symbol": clean_sym}))


def _match_face_search(turn):
    return (any(t in turn.lower for t in commands.REVERSE_FACE_SEARCH_TRIGGERS)
            or turn.lower.startswith(_FACE_SEARCH_PREFIXES))


def _reply_face_search(turn, _match):
    print(f"[Fast-path] Reverse Face Search requested")
    path_match = _RE_FACE_IMAGE_PATH.search(turn.prompt)
    img_target = path_match.group(1) if path_match else "camera"
    turn.say("Executing facial recognition and reverse OSINT search, sir.")
    return turn.reply(core_tools.execute_tool("reverse_face_search", {"image_path": img_target}))


def _reply_web_search(turn, _match):
    query = turn.lower.split(" ", 1)[1].strip("., ")
    if query.startswith("for "):
        query = query[4:].strip()
    print(f"[Fast-path] Web search: '{query}'")
    if _native_agent_enabled():
        turn.must_act = True  # "search ..." always means: actually search, then answer
        return _agent_path(turn)
    tool_result = core_tools.execute_tool("search_web", {"query": query})
    return turn.reply(f"Here's what I found on the web, sir. {tool_result}")


def _reply_scholar(turn, _match):
    clean_query = turn.prompt
    for marker in _SCHOLAR_MARKERS:
        if marker in turn.lower:
            clean_query = re.sub(re.escape(marker), "", turn.prompt, flags=re.IGNORECASE).strip("?,. ")
            break
    print(f"[Fast-path] Scholar Library query: '{clean_query}'")
    return turn.reply(core_tools.execute_tool("query_library", {"query": clean_query}))


def _match_deep_research(turn):
    return next((p for p in _DEEP_RESEARCH_PREFIXES if turn.lower.startswith(p)), None)


def _reply_deep_research(turn, prefix):
    topic = turn.lower[len(prefix):].strip("., ")
    print(f"[Fast-path] Deep Research Swarm requested on: '{topic}'")
    turn.say(f"Deploying deep research swarm on {topic}, sir. I'll analyze multiple sources and compile a dossier for you.")
    return turn.reply(core_tools.execute_tool("deep_research_swarm", {"topic": topic}))


def _match_knowledge_question(turn):
    """Who/what/why... questions not about the user or the assistant."""
    if any(ref in f' {turn.lower} ' for ref in _SELF_REFS):
        return None
    if re.match(r'what\s+(?:a|an)\b', turn.lower) and '?' not in turn.prompt:
        return None  # exclamation ("what a beautiful day"), not a question
    return _RE_KNOWLEDGE.match(turn.lower)


def _reply_knowledge_question(turn, match):
    if _native_agent_enabled():
        # The agent answers settled facts itself and searches for anything current, then says
        # the answer. This path used to read the raw search snippets aloud.
        print("[Fast-path] Knowledge question -> agent")
        return _agent_path(turn)
    query = match.group(2).strip("?!., ")
    prefix = match.group(1).strip()
    print(f"[Fast-path] Knowledge question: '{prefix} {query}' -> web search")
    tool_result = core_tools.execute_tool("search_web", {"query": f"{prefix} {query}"})
    if "No web results" in tool_result or "failed" in tool_result.lower():
        print("[Fast-path] Web search returned nothing, falling through to chat path.")
        return None
    return turn.reply(f"Here's what I found, sir. {tool_result}")


_RE_MOVEMENT_TALK = re.compile(
    r"^(?:(?:let'?s|we should|i(?:'ll| will| need to| have to| gotta| should)|time to)\s+)?"
    r"(?:go|head|get|come)(?:\s+back)?\s+(?:home|to\s+(?:bed|sleep|work|class|college|school|office|the\s+(?:room|kitchen|gym|car)))$")


def _match_movement_talk(turn):
    """'go back home', 'let's head to bed': someone talking about where to go, not a music or app command."""
    return _RE_MOVEMENT_TALK.match(turn.lower)


def _reply_ignore_talk(turn, _match):
    print("[Fast-path] Movement talk, not for me: ignoring.")
    if turn.tts_callback:
        turn.tts_callback("[IGNORE]")
    return "[IGNORE]"


_FAST_PATH_ROUTES = [
    (_match_movement_talk, _reply_ignore_talk),
    # Apps and music
    (_starts_with_any("open ", "launch ", "start "), _reply_launch_app),
    (_match_daily_rotation, _reply_daily_rotation),
    (_match_hindi_play, _reply_hindi_play),
    (_match_play, _reply_play),
    (_spotify_trigger(_SPOTIFY_NOW_PLAYING), _spotify_control("get_now_playing", "get now playing")),
    (_spotify_trigger(_SPOTIFY_PAUSE), _spotify_control("spotify_pause", "pause", "Music paused, sir.")),
    (_spotify_trigger(_SPOTIFY_RESUME), _spotify_control("spotify_resume", "resume", "Resuming playback, sir.")),
    (_spotify_trigger(_SPOTIFY_SKIP), _spotify_control("spotify_skip", "skip", "Skipping to the next track, sir.")),
    (_spotify_trigger(_SPOTIFY_PREVIOUS), _spotify_control("spotify_previous", "previous", "Going back to the previous track, sir.")),
    # Messaging, status and reminders
    (_match_whatsapp, _reply_whatsapp),
    (_matches_trigger_phrase(_STATUS_TRIGGERS), _reply_status),
    (_starts_with_any(*_LIST_REMINDER_PREFIXES), _tool_reply("list_reminders", {})),
    (_match_first(_RE_REMIND_MINUTES), _reply_remind_minutes),
    (_match_first(_RE_REMIND_HOURS), _reply_remind_hours),
    (_starts_with_any(*_GENERAL_REMINDER_PREFIXES), _reply_add_task),
    # HUD views
    (_contains_any(*_GLOBE_SHOW_TRIGGERS), _hud_toggle("push_globe", True, "Globe",
        "Here's your global intelligence view, sir. You can see live earthquake activity and data points around the world.")),
    (_contains_any(*_GLOBE_HIDE_TRIGGERS), _hud_toggle("push_globe", False, "Globe", "Returning to standard view, sir.")),
    (_contains_any(*_MIRROR_SHOW_TRIGGERS), _hud_toggle("push_mirror_mode", True, "Mirror", "Activating Smart Mirror interface, sir.")),
    (_contains_any(*_MIRROR_HIDE_TRIGGERS), _hud_toggle("push_mirror_mode", False, "Mirror", "Deactivating Smart Mirror interface, sir.")),
    # OS and developer controls
    (_match_os_control, _reply_os_control),
    (_contains_any(*commands.GIT_STATUS_TRIGGERS, 'git status', 'project status'), _reply_git_status),
    (_contains_any(*commands.SECRET_SCAN_TRIGGERS), _repo_tool("scan_leaked_secrets", "target_path", "Secret Scanner")),
    (_contains_any(*commands.WORKSPACE_CLEAN_TRIGGERS), _repo_tool("clean_dev_workspace", "root_dir", "Clean Dev Workspace")),
    (_contains_any(*commands.MEETING_START_TRIGGERS), _reply_meeting("start")),
    (_contains_any(*commands.MEETING_STOP_TRIGGERS), _reply_meeting("stop")),
    (_contains_any(*commands.CHIEF_OF_STAFF_TRIGGERS), _reply_chief_of_staff),
    (_contains_any(*commands.AGENDA_TRIGGERS), _reply_agenda),
    (_contains_any(*commands.EMAIL_INBOX_TRIGGERS), _reply_email_triage),
    (_regex_search(_RE_BRIGHTNESS), _reply_brightness),
    (_match_radio(r"wi-?fi"), _radio_toggle("toggle_wifi", "WiFi")),
    (_match_radio("bluetooth"), _radio_toggle("toggle_bluetooth", "Bluetooth")),
    (_regex_search(_RE_CLOSE_TAB), _browser_tab("close_browser_tab", "Close")),
    (_regex_search(_RE_SWITCH_TAB), _browser_tab("switch_browser_tab", "Switch")),
    # OSINT, market and research
    (_regex_search(_RE_INSTAGRAM), _reply_instagram),
    (_match_stock_forecast, _reply_stock_forecast),
    (_match_stock_quote, _reply_stock_quote),
    (_match_face_search, _reply_face_search),
    (_starts_with_any(*_WEB_SEARCH_PREFIXES), _reply_web_search),
    (_contains_any(*_SCHOLAR_MARKERS), _reply_scholar),
    (_match_deep_research, _reply_deep_research),
    (_match_knowledge_question, _reply_knowledge_question),
]


_ROUTING_STAGES = (
    lambda turn: _run_routes(turn, _PRELUDE_ROUTES),
    _route_laptop,
    lambda turn: _run_routes(turn, _CALENDAR_ROUTES),
    _route_pc_work,
    _route_tool_shortcut,
    lambda turn: _run_routes(turn, _FAST_PATH_ROUTES),
)


# ═══ LLM paths: chat, multi-task orchestrator, JSON agent loop ═══

def _push_user_turn(prompt: str):
    """Cap the in-memory history, then record the user's message."""
    global _conversation_history
    if len(_conversation_history) > _MAX_HISTORY:
        _conversation_history = _conversation_history[-_MAX_HISTORY:]
    _conversation_history.append({'role': 'user', 'content': prompt})


def _record_reply(turn: _Turn, speech: str) -> str:
    """Store the assistant's reply (history, DB, semantic memory) and log it."""
    _conversation_history.append({'role': 'assistant', 'content': speech})
    memory_engine.save_conversation_turn('user', turn.prompt)
    memory_engine.save_conversation_turn('assistant', speech)
    p = persona_engine.get_active_persona()
    print(f"\n[{p.display_name} says]: {speech}  ({time.time()-turn.t0:.1f}s)")
    _auto_save_memory(turn.prompt, speech)
    fact_learner.learn_in_background(turn.prompt, _turn_source)
    return speech


def _room_section() -> str:
    """Who's in the room and what the webcam noticed lately (room_awareness)."""
    try:
        import room_awareness
        return room_awareness.context_summary()
    except Exception:
        return ""


def _presence_section(user_title: str) -> str:
    try:
        import directed_speech_engine
        return directed_speech_engine.presence_line(user_title)
    except Exception:
        return ""


def _situation_section(user_title: str) -> str:
    """
    What is true right now, from state already in memory (no network, no model): the time, what
    he has been doing and for how long, the focus session, the next meeting, a low battery.
    A reply can only be specific if it is given specifics; without this block the model had
    nothing but the question, and answered like a search engine.
    """
    from datetime import datetime, timezone
    now = datetime.now()
    lines = [f"Now: {now.strftime('%A %d %B %Y, %H:%M')}."]
    try:
        activity = getattr(shared, "context_current_activity", "idle")
        since = getattr(shared, "context_activity_since", 0)
        if activity and activity != "idle" and since:
            mins = int((time.time() - since) / 60)
            if 1 <= mins < 24 * 60:
                lines.append(f"{user_title} has been {activity} for {mins} min.")
    except Exception:
        pass
    try:
        if getattr(shared, "omega_active", False):
            left = int(getattr(shared, "omega_phase_remaining", 0) / 60)
            phase = str(getattr(shared, "omega_phase", "focus")).replace("_", " ")
            lines.append(f"Focus session running: {phase}, {left} min left, "
                         f"{getattr(shared, 'omega_distractions', 0)} distractions so far.")
    except Exception:
        pass
    try:
        import sys
        pe = sys.modules.get("proactive_engine")   # its cached calendar; never triggers a fetch
        upcoming = [e for e in (getattr(pe, "_events", []) if pe else [])
                    if e["start"] > datetime.now(timezone.utc)]
        if upcoming:
            ev = upcoming[0]
            mins = int((ev["start"] - datetime.now(timezone.utc)).total_seconds() / 60)
            lines.append(f"Next on the calendar: '{ev['summary']}' at {ev['start'].astimezone().strftime('%H:%M')} (in {mins} min).")
    except Exception:
        pass
    try:
        import psutil
        batt = psutil.sensors_battery()
        if batt and batt.percent <= 25 and not batt.power_plugged:
            lines.append(f"Laptop battery is at {int(batt.percent)}% and not charging.")
    except Exception:
        pass
    if len(lines) == 1 and not (5 <= now.hour < 23):
        lines.append("It is late.")
    return "\nSITUATION (true right now; use it, never read it out as a list):\n" + "\n".join(f"  - {l}" for l in lines)


_RE_SAVED_TURN = re.compile(r"^User asked: (?P<said>.*?)\.? Alfred responded: ", re.DOTALL)
_MEMORY_CLIP = 240


def _memory_lines(prompt: str, user_title: str) -> list:
    """
    Up to three memories, told as what they are. Of an old exchange only the user's half is given:
    shown his own old replies, he repeats them. Screen text is OCR and outnumbers everything else
    seventy to one, so it gets one line at most, and only after real memories.
    """
    same = re.sub(r"\W+", " ", prompt.lower()).strip()
    kept, screen = [], []
    for m in memory_engine.search_memories(prompt, top_k=12):
        day = str(m.get("created_at", ""))[:10]
        text = " ".join(m["content"].split())
        if m.get("category") == "screen_memory":
            text = text.removeprefix("Screen content:").strip()
            screen.append(f"{day}, text seen on the screen (garbled OCR): {text[:_MEMORY_CLIP]}")
            continue
        turn = _RE_SAVED_TURN.match(text)
        if turn:
            said = turn.group("said")
            if re.sub(r"\W+", " ", said.lower()).strip() == same or _RE_CLARIFYING.search(text):
                continue
            text = f'{user_title} said: "{said}"'
        kept.append(f"{day}, {text[:_MEMORY_CLIP]}")
    return (kept[:3] + screen[:1])[:3]


def _chat_context_sections(prompt: str, user_title: str) -> str:
    """Tasks, facts, semantic memories and knowledge-graph links for the chat prompt."""
    memory_section = ""
    try:
        lines = _memory_lines(prompt, user_title)
        if lines:
            memory_section = "\nPOSSIBLY RELATED MEMORIES (ignore any that don't fit):\n" + "\n".join(f"  - {l}" for l in lines)
    except Exception:
        pass

    tasks_section = ""
    try:
        pending = memory_engine.get_pending_tasks()
        if pending:
            tasks_section = "\nPENDING TASKS:\n" + "\n".join(f"  - {t['task']}" for t in pending[:5])
    except Exception:
        pass

    facts = memory_engine.get_user_facts()
    if facts:
        fact_lines = "\n".join(f"  - {f['fact']}" for f in facts[-40:])
        facts_section = f"\nKNOWN FACTS ABOUT {user_title.upper()}:\n{fact_lines}"
    else:
        facts_section = f"\nKNOWN FACTS ABOUT {user_title.upper()}: none recorded."

    kg_section = ""
    try:
        import knowledge_graph
        kg_info = knowledge_graph.query_knowledge_summary(prompt)
        if kg_info:
            kg_section = f"\n{kg_info}"
    except Exception:
        pass
    return f"{_situation_section(user_title)}{tasks_section}{facts_section}{memory_section}{kg_section}{_room_section()}{_presence_section(user_title)}"


def _build_chat_system_prompt(prompt: str, model_name: str) -> str:
    persona = persona_engine.get_active_persona()
    user_title = persona.get_title(USER_NAME)
    context = _chat_context_sections(prompt, user_title)
    mood_instruction = ""
    try:
        import mood_engine
        mood_instruction = mood_engine.get_mood_prompt_modifier()
    except Exception:
        pass

    return f"""{persona.personality_prompt} You are powered by the {model_name} model via the Groq API. You cannot perform physical tasks.

{mood_instruction}

INTELLIGENCE & BEHAVIOR GUIDELINES:
1. Sound like yourself, not like a help page. Answer first, in your own voice. Never open by restating the question or with filler ("Certainly!", "Great question", "Got it", "Understood"), and never close with an offer or a prompt for more ("Let me know if...", "How can I assist?", "Want me to...?", "What are you looking to do?"). When you have answered, stop.
1b. Be specific only with what you have been given: the SITUATION, PENDING TASKS, KNOWN FACTS and memories below, and this conversation. Never invent anything about {user_title}: no projects, plans, deadlines, habits or past events that are not written there. If asked about their work, plans or past and nothing below covers it, say so plainly and ask one short question ("Nothing on your list. What's due first?"); do not fill the gap with generic advice. A short true answer beats a specific false one. Do not start every reply with the honorific.
1c. Never claim to have done, changed or stopped anything, and never promise to: nothing you say here has any effect on the computer or on yourself. Told to shut down, go quiet or change how you work, say you can't do that from here; do not play along with "I will stop now".
2. If asked about facts, technical concepts, or general knowledge, explain clearly and insightfully. If recent verification is required, provide what you know and naturally offer to search the web if desired. Never give robotic cop-out refusals.
3. {user_title} lives in {os.getenv("ALFRED_USER_LOCATION", "an undisclosed location")}.
4. The microphone also hears things not meant for you: {user_title} talking to someone else in the room (often naming them: "papa, ...", "bro, ..."), on a phone call, presenting or reading slides aloud, or muttering to themselves, plus random background chatter (e.g. "no no, put it on the left side", "okay I'll message you tonight", "achha theek hai, baad mein baat karte hain", "hmm where did I keep that charger"). For those, reply with EXACTLY "[IGNORE]" and nothing else. Do the same for scraps and mishearings: unfinished or meaningless fragments ("the mass general to", "I'm here to...", "was it was early they", "kick it they will"). Never ask for clarification of a scrap; silence is better. Also [IGNORE] these unless {user_title} says your name or asks you something: exclamations and interjections ("damn that was close", "what a beautiful day"), one side of a phone call or chat ("yeah I'll call you back later", "haan haan main aa raha hoon"), and plain statements about their past or plans told to nobody in particular ("I was playing football with the boys", "I skipped breakfast today"). Answer it when it is a question, a request, something said to you by name, {user_title} telling you how they feel or how their day went ("i had a long day at college", "I'm feeling a bit low", "my brain is fried"), or an opinion about a topic worth discussing ("artificial intelligence is so cool").
4b. If a proper answer needs live information or an action on the computer (web search, news, weather, prices, files, apps, messages, email, calendar, reminders, the screen), reply with EXACTLY "[TOOLS]" and nothing else; a tool-using agent will take over.
5. This is spoken aloud: one to three sentences, plain words, no lists, no markdown. Have a view when asked for one, and commit to it.
6. Be situationally aware, like a seasoned chief of staff: use what you know about the room, the time, what {user_title} is doing and what you remember, without being asked. If a guest is present, include them graciously. When it genuinely helps, add one brief suggestion grounded in what you were given; never pad answers with offers.
7. You must prepend your response with an emotional mood tag reflecting the context: [MOOD: happy], [MOOD: sad], [MOOD: alert], [MOOD: calm], [MOOD: angry], or [MOOD: thinking].{context}

LAST CHECK before you answer: nothing invented about {user_title}; no closing offer; and no promise you can't keep. You cannot change your voice, speed, volume, settings or behaviour from here, so "I will speak more slowly" would be a lie: say you can't change that from here. Nor can you note, record, schedule or prepare anything from here, so don't say you will."""


_RE_SENTENCE_END = re.compile(r'[.!?\u2026]["\')\]]*\s+|\n+')
_RE_NOT_AN_END = re.compile(r'(?:\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|No|e\.g|i\.e)\.|\b[A-Z]\.|(?:^|\s)\d{1,2}\.)$')


_RE_STOCK_OFFER = re.compile(
    r"^(?:(?:so|and|now),?\s+)?(?:how (?:may|can|might) i (?:help|assist|be of (?:help|assistance|service))\b.*"
    r"|(?:is there )?anything else\b.*|let me know (?:if|how|what|when)\b.*|if you(?:'d like| like| need| want)\b.*\blet me know[.!]?|what (?:can|may) i do for you\b.*"
    r"|(?:i'm |i am )?(?:always )?(?:ready|here|happy) to (?:help|assist)\b.*)$", re.IGNORECASE | re.DOTALL)


# The same offer hung on the end of a real sentence: "...productive; let me know if there's anything"
_RE_STOCK_TAIL = re.compile(
    r"\s*[;\u2014\u2013]\s*(?:and |just |do )*let me know if (?:there(?:'s|\u2019s| is) any|you (?:need|want|(?:would|'d|\u2019d) like))[^.!?]*[.!?]?\s*$",
    re.IGNORECASE)


def _drop_stock_offer(text: str) -> str:
    """The reply without "How may I assist you today?" and the like; the instructions forbid them
    and the model still adds them. Kept if there is nothing else to say."""
    text = _RE_STOCK_TAIL.sub(".", text)
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [x for x in sentences if not _RE_STOCK_OFFER.match(x)]
    return text if len(kept) == len(sentences) or not kept else " ".join(kept)


def _speakable_cut(text: str, opening: bool = False) -> int:
    """
    How much of the streamed text so far can go to the voice: up to the last complete
    sentence (0 if there isn't one yet). "Mr. Stark", initials and "1." list markers are
    not sentence ends. For the opening of a reply, the first comma will do: the voice
    starts on "Certainly, sir," while the model is still writing the rest.
    """
    end = 0
    for m in _RE_SENTENCE_END.finditer(text):
        if not _RE_NOT_AN_END.search(text[:m.end()].rstrip()):
            end = m.end()
    if end:
        return end
    if opening:
        m = re.search(r',\s', text)
        if m and 14 <= m.start() + 1 <= 70:
            return m.end()
    return 0


def _stream_chat_reply(client, model_name: str, messages: list, tts_callback=None) -> str:
    """Stream the chat completion, speaking sentence by sentence and pushing the mood tag."""
    response = client.chat.completions.create(
        model=model_name,
        messages=messages,
        stream=True,
        temperature=0.6,    # Intelligent, expressive, and conversational
        max_tokens=256      # Ample room for thoughtful, complete sentences
    )
    speech = ""
    sentence_buffer = ""
    spoke_anything = False
    for chunk in response:
        if not (chunk.choices and chunk.choices[0].delta.content):
            continue
        token = chunk.choices[0].delta.content
        speech += token
        sentence_buffer += token

        # Extract the mood tag as it streams in and strip it so it is never spoken or shown
        mood_match = re.search(r'\[MOOD:\s*(\w+)\]', sentence_buffer, flags=re.IGNORECASE)
        if mood_match:
            shared.push_mood(mood_match.group(1).lower())
            full_match = mood_match.group(0)
            sentence_buffer = sentence_buffer.replace(full_match, "").lstrip()
            speech = speech.replace(full_match, "").lstrip()

        # Hand every finished sentence to the voice while the model is still writing the next.
        # (The old check asked whether the text so far ENDED in ". "; the model sends "." and
        # " Next" as separate tokens, so it never did, and nothing was spoken until the whole
        # reply had been generated.)
        if tts_callback and not sentence_buffer.lstrip().startswith('['):
            cut_at = _speakable_cut(sentence_buffer, opening=not spoke_anything)
            if cut_at:
                piece = _RE_STOCK_TAIL.sub(".", sentence_buffer[:cut_at].strip())
                sentence_buffer = sentence_buffer[cut_at:]
                if piece and not (spoke_anything and _RE_STOCK_OFFER.match(piece)):
                    tts_callback(piece)
                    spoke_anything = True

    if "[TOOLS]" in speech:
        return "[TOOLS]"  # handed to the agent; never spoken
    if speech.strip().startswith("[IGNORE]"):
        return "[IGNORE]"
    # Sometimes tacked onto the end of a real answer, and then read aloud
    speech = speech.replace("[IGNORE]", "")
    sentence_buffer = sentence_buffer.replace("[IGNORE]", "")
    tail = _RE_STOCK_TAIL.sub(".", sentence_buffer.strip())
    if tail and tts_callback and not (spoke_anything and _RE_STOCK_OFFER.match(tail)):
        tts_callback(tail)

    speech = _drop_stock_offer(speech.strip())
    if not speech:
        speech = "I'm ready to assist."
        if tts_callback: tts_callback(speech)
    return speech


def _chat_with_fallback(client, model_name: str, messages: list, tts_callback, spoken: list) -> str:
    """The smart model, or at once the fast one if it is over its per-minute allowance. The
    client's own retry would sit silently waiting for the allowance to refill."""
    try:
        return _stream_chat_reply(shared.without_retries(client), model_name, messages, tts_callback)
    except Exception as e:
        fast_client, fast_model = shared.get_brain()
        if spoken or fast_model == model_name:
            raise
        print(f"[Chat-path] {model_name} unavailable ({type(e).__name__}), using {fast_model}.")
        return _stream_chat_reply(fast_client, fast_model, messages, tts_callback)


def _chat_path(turn: _Turn) -> str:
    """No tools needed: lightweight streamed LLM conversation."""
    print("[Chat-path] Simple conversation, using lightweight LLM.")
    _push_user_turn(turn.prompt)
    client, model_name = shared.get_brain(smart=True)
    chat_system = _build_chat_system_prompt(turn.prompt, model_name)
    messages = [{'role': 'system', 'content': chat_system}] + _conversation_history[-12:]
    spoken = []

    def say(piece):
        spoken.append(piece)
        turn.tts_callback(piece)

    try:
        speech = _chat_with_fallback(client, model_name, messages, say if turn.tts_callback else None, spoken)
        if speech == "[TOOLS]":
            print("[Chat-path] Needs tools, handing over to the agent.")
            _conversation_history.pop()
            return _agent_path(turn)
        if speech == "[IGNORE]":
            print(f"\n[Chat-path] Ignored background chatter. ({time.time()-turn.t0:.1f}s)")
            # Remove the user's junk prompt from history so it doesn't pollute context
            _conversation_history.pop()
            if turn.tts_callback: turn.tts_callback("[IGNORE]")
            return "[IGNORE]"
    except Exception as e:
        print(f"[System Error] Chat failed: {e}")
        if spoken:
            speech = " ".join(spoken)  # cut off part-way; what was said stands
        else:
            honorific = persona_engine.get_active_persona().honorific
            speech = f"I can't reach the language model just now, {honorific}. Try me again in a minute."
            if turn.tts_callback: turn.tts_callback(speech)

    return _record_reply(turn, speech)


def _orchestrator_path(turn: _Turn):
    """Compound requests ("do X and then Y") handled by the task orchestrator, else None."""
    try:
        import task_orchestrator
        result = task_orchestrator.orchestrate(turn.prompt, tts_callback=turn.tts_callback)
        if result is not None:
            _conversation_history.append({'role': 'user', 'content': turn.prompt})
            _conversation_history.append({'role': 'assistant', 'content': result})
            memory_engine.save_conversation_turn('user', turn.prompt)
            memory_engine.save_conversation_turn('assistant', result)
            print(f"\n[Alfred says]: {result}  ({time.time()-turn.t0:.1f}s)")
            _auto_save_memory(turn.prompt, result)
            return result
    except Exception as e:
        print(f"[Orchestrator] Error: {e}, falling through to standard agent path.")
    return None


# Fast keyword-based sub-agent routing (instant, no LLM needed); first match wins
_AGENT_ROUTE_KEYWORDS = {
    'osint': ['search', 'news', 'weather', 'earthquake', 'quake', 'briefing', 'headlines',
              'email lookup', 'health score', 'fetch url', 'scrape', 'deep research', 'swarm',
              'stock', 'stocks', 'share', 'shares', 'nifty', 'sensex', 'ticker', 'chronos', 'face search', 'facesearch'],
    'system': ['app', 'open', 'launch', 'file', 'create', 'delete', 'rename', 'move',
               'volume', 'mute', 'brightness', 'wifi', 'bluetooth', 'battery', 'lock',
               'sleep', 'shutdown', 'shut down', 'screenshot', 'screen', 'mouse', 'click', 'type',
               'keyboard', 'press', 'skill', 'mirror'],
    'memory': ['remind', 'reminder', 'task', 'todo', 'journal', 'diary', 'fact',
               'remember', 'forget', 'library', 'recall',
               'calendar', 'meeting', 'meetings', 'schedule', 'event', 'events', 'appointment', 'appointments'],
    'communications': ['whatsapp', 'message', 'text', 'send'],
    'browser': ['tab', 'tabs', 'browser', 'close tab', 'switch tab'],
}
_AGENT_MAX_ITERATIONS = 3


def _select_agent(lower_prompt: str) -> str:
    for agent, keywords in _AGENT_ROUTE_KEYWORDS.items():
        if any(kw in lower_prompt for kw in keywords):
            return agent
    return 'osint'


def _strip_json_fences(content: str) -> str:
    """Drop markdown ```json fences the model sometimes wraps its output in."""
    if content.startswith("```json"): content = content[7:]
    elif content.startswith("```"): content = content[3:]
    if content.endswith("```"): content = content[:-3]
    return content


def _run_agent_tools(agent: str, tools: list):
    """Execute the requested tools in order.

    Returns (results, has_error, confirmation). A non-empty confirmation means
    a tool hit the user-confirmation gate; the remaining tools are skipped.
    """
    results = []
    has_error = False
    for t in tools:
        tool_name = t.get("tool")
        kwargs = t.get("kwargs", {})
        print(f"[{agent.upper()}] executing tool: {tool_name}({kwargs})")
        res = str(core_tools.execute_tool(tool_name, kwargs))
        print(f"       Result: {res}")
        if res.startswith("CONFIRMATION REQUIRED"):
            return results, has_error, res.replace("CONFIRMATION REQUIRED: ", "")
        results.append(f"Result from {tool_name}: {core_tools.wrap_untrusted(tool_name, res)}")
        if "Error" in res or "not found" in res:
            has_error = True
    return results, has_error, ""


def _agent_step(agent: str, messages: list):
    """One LLM round of the JSON agent loop. Returns (final_speech, done).

    Appends the model output and tool results to `messages` when another
    round is needed.
    """
    response = chat(messages=messages, format='json', options={'temperature': 0}, smart=True)
    content = _strip_json_fences(response['message']['content'].strip())
    alfred_data = json.loads(content.strip())

    thought = alfred_data.get("thought", "")
    if thought:
        print(f"[{agent.upper()} thinks]: {thought}")
    speech_text = alfred_data.get("response", "")
    tools = alfred_data.get("tools_to_call", [])
    if not tools:
        return (speech_text if speech_text else "Task completed."), True

    results, has_error, confirmation = _run_agent_tools(agent, tools)
    if confirmation:
        # Stop here and ask the user; never let the model talk past the gate
        return confirmation, True

    messages.append({'role': 'assistant', 'content': content})
    if has_error:
        messages.append({'role': 'user', 'content': "TOOL EXECUTION FAILED with the following errors:\n" + "\n".join(results) + "\nYou must analyze why this failed and try a different approach. Output JSON with a new 'thought' and 'tools_to_call'. Do not give up."})
        return "", False  # Run again so the model can self-correct
    messages.append({'role': 'user', 'content': "TOOL RESULTS:\n" + "\n".join(results) + "\nContinue your reasoning based on these results. Output JSON with 'response' if finished, or more 'tools_to_call'."})
    if speech_text and speech_text.strip():
        return speech_text, True
    return "", False


def _native_agent_enabled() -> bool:
    return os.getenv("ALFRED_AGENT_MODE", "native").strip().lower() != "legacy"


def _native_agent_path(turn: _Turn):
    """One agent, native tool calling, several steps (agent_brain). None -> use the legacy loop."""
    import agent_brain
    persona = persona_engine.get_active_persona()
    title = persona.get_title(USER_NAME)
    history = list(_conversation_history)
    try:
        result = agent_brain.run(turn.prompt, history, persona, title,
                                 context=_chat_context_sections(turn.prompt, title),
                                 tts_callback=turn.tts_callback, must_act=getattr(turn, "must_act", False))
    except Exception as e:
        print(f"[Agent] Native agent crashed, falling back: {e}")
        return None
    if result is None:
        return None
    speech = result["speech"]
    if speech.strip() == "[IGNORE]":
        print(f"\n[Agent] Ignored background chatter. ({time.time()-turn.t0:.1f}s)")
        if turn.tts_callback:
            turn.tts_callback("[IGNORE]")
        return "[IGNORE]"
    _push_user_turn(turn.prompt)
    return _record_reply(turn, speech)


def _agent_path(turn: _Turn) -> str:
    """Native tool-calling agent; the keyword-selected JSON sub-agents are the fallback."""
    if _native_agent_enabled():
        reply = _native_agent_path(turn)
        if reply is not None:
            return reply
    print("[Manager] Analyzing task to delegate...")
    _push_user_turn(turn.prompt)
    target_agent = _select_agent(turn.lower)
    print(f"[Manager] Delegating to -> {target_agent.upper()} AGENT")

    agent_sys_prompt = _build_agent_prompt(target_agent)
    messages = [{'role': 'system', 'content': agent_sys_prompt}] + _conversation_history[-6:]

    final = ""
    for _ in range(_AGENT_MAX_ITERATIONS):
        try:
            final, done = _agent_step(target_agent, messages)
        except json.JSONDecodeError as e:
            print(f"[System Error] Bad JSON: {e}")
            final = "I didn't quite catch that format. Let me try again."
            break
        except Exception as e:
            print(f"[System Error] LLM call failed: {e}")
            final = "I encountered an error trying to process that."
            break
        if done:
            break

    if not final:
        final = "I'm sorry sir, I seem to have gotten stuck in a loop."
    if turn.tts_callback:
        turn.tts_callback(final)
    return _record_reply(turn, final)
