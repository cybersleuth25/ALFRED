"""
Tripwire Engine for Alfred (Feature 5: Anomaly Detection & Digital Tripwire).
=============================================================================
Provides active cyber-defense and physical sentinel capabilities:
1. USB / Removable Drive Insertion Monitoring
2. Rogue Process Detection (miners, scripts that download and run code or hide themselves)
3. After-Hours Sentry (1 AM - 6 AM Unauthorized Physical Access Detection)
4. Automated Evidence Capture (Webcam Snapshots) & Telegram Photo Dispatch
"""

import base64
import os
import re
import time
import threading
import datetime
import psutil
import cv2

import shared
import memory_engine

try:
    import telegram_notifier
    _telegram_available = telegram_notifier.is_available()
except ImportError:
    _telegram_available = False

INCIDENTS_DIR = os.path.join(os.path.dirname(__file__), "assets", "incidents")
os.makedirs(INCIDENTS_DIR, exist_ok=True)
WORKSPACE_INCIDENTS_DIR = os.path.join(os.path.dirname(__file__), "Alfred_Workspace", "incidents")
os.makedirs(WORKSPACE_INCIDENTS_DIR, exist_ok=True)

# Known cryptominer or malicious signatures
_SUSPICIOUS_NAMES = frozenset([
    "xmrig.exe", "ethminer.exe", "minergate.exe", "ccminer.exe", "cpuminer.exe",
    "phoenixminer.exe", "nbminer.exe", "t-rex.exe", "nanominer.exe"
])

_tripwire_running = False
_known_drives = set()
_checked = set()                # (pid, start time) of programs already looked at
_last_after_hours_alert = 0
OWNER_SEEN_WITHIN = 600.0       # seconds since the camera last recognised the owner
_lock = threading.Lock()


def _get_current_drives() -> set:
    """Returns set of all currently mounted partition mountpoints."""
    try:
        return {p.mountpoint.upper() for p in psutil.disk_partitions(all=True) if p.mountpoint}
    except Exception:
        return set()


def capture_security_snapshot(reason: str = "tripwire") -> str:
    """
    Captures a webcam frame or screenshot as evidence, saves it, and returns the filepath.
    """
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filepath = os.path.join(INCIDENTS_DIR, f"{reason}_{timestamp}.jpg")

    captured = False

    # 1. Try to grab frame from shared vision / security engine if active
    try:
        import security_engine
        if hasattr(security_engine, "get_latest_frame"):
            frame = security_engine.get_latest_frame()
            if frame is not None and frame.size > 0:
                cv2.imwrite(filepath, frame)
                captured = True
    except Exception:
        pass

    # 2. If not captured, open webcam directly for a quick frame grab
    if not captured:
        try:
            cam_idx = int(os.getenv("CAMERA_INDEX", "0"))
            cap = cv2.VideoCapture(cam_idx, cv2.CAP_DSHOW)
            if cap.isOpened():
                ret, frame = cap.read()
                if ret and frame is not None:
                    cv2.imwrite(filepath, frame)
                    captured = True
                cap.release()
        except Exception:
            pass

    # 3. Fallback: Screen capture if webcam unavailable
    if not captured:
        try:
            import pyautogui
            screenshot = pyautogui.screenshot()
            screenshot.save(filepath)
            captured = True
        except Exception:
            pass

    return filepath if (captured and os.path.exists(filepath)) else ""


# ==========================================
# SUB-MONITOR 1: USB / HARDWARE TRIPWIRE
# ==========================================

def _usb_monitor_loop():
    """Continuously checks for newly attached drives and flash disks."""
    global _known_drives
    _known_drives = _get_current_drives()
    print(f"[Tripwire Engine] USB Monitor active. Known drives: {_known_drives}")

    while _tripwire_running:
        try:
            time.sleep(3)
            current_drives = _get_current_drives()
            new_drives = current_drives - _known_drives
            _known_drives = current_drives  # Update immediately to avoid repeating

            if new_drives:
                drive_str = ", ".join(new_drives)
                print(f"[Tripwire Engine] 🚨 USB INSERTION DETECTED: {drive_str}")

                # 1. Capture photo evidence immediately
                snapshot_path = ""
                try:
                    snapshot_path = capture_security_snapshot(reason="usb_insertion")
                    print(f"[Tripwire Engine] Snapshot captured: {snapshot_path}")
                except Exception as e:
                    print(f"[Tripwire Engine] Snapshot capture error: {e}")

                # 2. Log incident to database
                inc_id = 0
                try:
                    details = f"New removable hardware / drive connected: {drive_str}"
                    inc_id = memory_engine.log_security_incident(
                        incident_type="usb_insertion",
                        severity="high",
                        details=details,
                        snapshot_path=snapshot_path
                    )
                except Exception as e:
                    print(f"[Tripwire Engine] Incident logging error: {e}")

                # 3. Say it (the phone gets one message, with the photo, below)
                try:
                    shared.safe_speak(f"Security alert: New USB storage device {drive_str} has been connected to the system.")
                except Exception as e:
                    print(f"[Tripwire Engine] Speech alert error: {e}")

                # 4. Dispatch Telegram Photo Alert
                try:
                    import telegram_notifier
                    if telegram_notifier.is_available():
                        has_photo = bool(snapshot_path and os.path.exists(snapshot_path))
                        sent = telegram_notifier.notify(
                            "Digital Tripwire: USB Insertion", "Photo evidence attached." if has_photo else "",
                            severity="critical", category="Security",
                            fields={"Drive(s)": drive_str,
                                    "Time": datetime.datetime.now().strftime('%I:%M:%S %p'),
                                    "Incident": f"#{inc_id}"},
                            photo=snapshot_path if has_photo else None,
                        )
                        print(f"[Tripwire Engine] Telegram USB alert sent: {sent}")
                except Exception as e:
                    print(f"[Tripwire Engine] Telegram alert failed: {e}")

        except Exception as e:
            print(f"[Tripwire Engine] USB monitor loop error: {e}")
            time.sleep(5)


# ==========================================
# SUB-MONITOR 2: PROCESS ANOMALY SCANNER
# ==========================================

_SHELLS = frozenset(["powershell.exe", "pwsh.exe", "cmd.exe", "mshta.exe", "wscript.exe", "cscript.exe", "rundll32.exe"])
_RE_ENCODED = re.compile(r"\s-e(?:c|n[a-z]*)?\s+([a-z0-9+/=]{16,})", re.IGNORECASE)
_RE_HIDDEN = re.compile(r"-w(?:indowstyle)?\s+hidden", re.IGNORECASE)
_RE_FETCHES = re.compile(r"downloadstring|downloaddata|net\.webclient|invoke-webrequest|invoke-restmethod|\b(?:iwr|irm|curl)\b|https?://", re.IGNORECASE)
_RE_RUNS_TEXT = re.compile(r"\biex\b|invoke-expression|frombase64string|\[reflection\.assembly\]", re.IGNORECASE)


def _decoded(command: str) -> str:
    """What an -EncodedCommand really says, or ""."""
    match = _RE_ENCODED.search(command)
    if not match:
        return ""
    try:
        text = match.group(1)
        return base64.b64decode(text + "=" * (-len(text) % 4)).decode("utf-16-le", errors="ignore")
    except Exception:
        return ""


def judge_process(name: str, cmdline: list) -> tuple:
    """
    ("alert", why): worth your phone. ("note", why): unusual, kept in the incident list on the PC.
    (None, ""): ordinary.

    "Uses a lot of CPU" and "was started with -ExecutionPolicy Bypass" describe Windows Defender, Discord and
    every developer tool: 550 of the first 603 incidents were those. What malware does is fetch code from the
    internet and run it unseen, or hide its window *and* its command, or mine; that is what alerts now. An
    encoded command is opened and read rather than suspected for being encoded.
    """
    name = (name or "").lower()
    command = " ".join(cmdline or [])
    if name in _SUSPICIOUS_NAMES or "stratum+tcp://" in command.lower():
        return "alert", f"Known cryptomining process detected: {name}"
    if name in _SHELLS:
        inside = _decoded(command)
        everything = f"{command} {inside}"
        if _RE_FETCHES.search(everything) and _RE_RUNS_TEXT.search(everything):
            return "alert", f"A script downloads code and runs it: {(inside or command)[:150]}"
        if _RE_HIDDEN.search(command) and _RE_ENCODED.search(command):
            return "alert", f"A script hides both its window and its command: {(inside or command)[:150]}"
        if _RE_HIDDEN.search(command):
            return "note", f"Script running in a hidden window: {command[:150]}"
    return None, ""


_reported_at = {}               # (level, program) -> when, so one program isn't reported over and over
_REPORT_AGAIN = {"alert": 3600.0, "note": 86400.0}


def _report_process(level: str, name: str, pid: int, reason: str, exe: str):
    """One line in the incident list and, for an alert, one message. No photo: a program has no face."""
    now = time.time()
    if now - _reported_at.get((level, name), 0) < _REPORT_AGAIN[level]:
        return
    _reported_at[(level, name)] = now
    print(f"[Tripwire Engine] {'🚨 PROCESS ALERT' if level == 'alert' else 'Noted'} (PID {pid}): {reason}")
    inc_id = memory_engine.log_security_incident(
        incident_type="rogue_process", severity="critical" if level == "alert" else "low",
        details=f"{reason} | PID: {pid} | Exe: {exe or 'Unknown'}", snapshot_path="")
    if level == "alert" and _telegram_available:
        try:
            telegram_notifier.notify("Rogue Process Detected", reason, severity="critical", category="Security",
                                     fields={"Process": name, "PID": pid, "Incident": f"#{inc_id}"})
        except Exception as e:
            print(f"[Tripwire Engine] Telegram alert failed: {e}")


def _process_scanner_loop():
    """Every 30 s, looks at the programs that weren't there before."""
    while _tripwire_running:
        try:
            time.sleep(30)
            running = set()
            for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'exe', 'create_time']):
                try:
                    info = proc.info
                    key = (info['pid'], info.get('create_time'))
                    running.add(key)
                    if key in _checked or info['pid'] <= 4:
                        continue
                    _checked.add(key)
                    level, reason = judge_process(info['name'], info.get('cmdline') or [])
                    if level:
                        _report_process(level, (info['name'] or '').lower(), info['pid'], reason, info.get('exe'))
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            _checked.intersection_update(running)

        except Exception as e:
            print(f"[Tripwire Engine] Process scanner error: {e}")
            time.sleep(10)


# ==========================================
# SUB-MONITOR 3: AFTER-HOURS SENTRY
# ==========================================

def _after_hours_sentry_loop():
    """Checks for unauthorized desktop access outside regular active hours."""
    global _last_after_hours_alert

    while _tripwire_running:
        try:
            time.sleep(15)
            now = datetime.datetime.now()
            hour = now.hour

            # After-hours defined as 01:00 to 06:00
            start_hour = int(os.getenv("AFTER_HOURS_START", "1"))
            end_hour = int(os.getenv("AFTER_HOURS_END", "6"))

            is_after_hours = False
            if start_hour < end_hour:
                is_after_hours = start_hour <= hour < end_hour
            else:
                is_after_hours = hour >= start_hour or hour < end_hour

            if not is_after_hours:
                continue

            # Check if there is active activity right now
            if shared.context_presence == "present" and shared.context_current_activity != "idle":
                # The camera knows him: working late is not a break-in
                if time.time() - getattr(shared, "owner_seen_at", 0) < OWNER_SEEN_WITHIN:
                    continue
                # Rate limit to once an hour
                if time.time() - _last_after_hours_alert > 3600:
                    _last_after_hours_alert = time.time()
                    print("[Tripwire Engine] 🚨 AFTER-HOURS DESKTOP ACTIVITY DETECTED!")

                    snapshot_path = capture_security_snapshot(reason="after_hours_access")
                    details = f"Physical desktop activity detected at {now.strftime('%I:%M %p')}. Activity: {shared.context_current_activity}"

                    inc_id = memory_engine.log_security_incident(
                        incident_type="after_hours_access",
                        severity="critical",
                        details=details,
                        snapshot_path=snapshot_path
                    )

                    if _telegram_available and snapshot_path:
                        try:
                            telegram_notifier.notify(
                                "After-Hours Access", "Photo of current user attached.",
                                severity="critical", category="Security",
                                fields={"Time": now.strftime('%I:%M:%S %p'),
                                        "Activity": shared.context_current_activity,
                                        "Incident": f"#{inc_id}"},
                                photo=snapshot_path,
                            )
                        except Exception as e:
                            print(f"[Tripwire Engine] Telegram alert failed: {e}")

                    # Auto-lock if configured in .env
                    if os.getenv("AFTER_HOURS_AUTO_LOCK", "false").lower() == "true":
                        try:
                            import ctypes
                            ctypes.windll.user32.LockWorkStation()
                            print("[Tripwire Engine] Workstation locked automatically.")
                        except Exception as e:
                            print(f"[Tripwire Engine] Auto-lock failed: {e}")

        except Exception as e:
            print(f"[Tripwire Engine] After-hours sentry error: {e}")
            time.sleep(15)


# ==========================================
# PUBLIC API & CONTROL
# ==========================================

def kill_process(pid: int) -> dict:
    """Terminates a process by PID."""
    try:
        proc = psutil.Process(pid)
        proc_name = proc.name()
        proc.kill()
        return {"success": True, "message": f"Process {proc_name} (PID {pid}) successfully terminated."}
    except psutil.NoSuchProcess:
        return {"success": False, "error": f"PID {pid} no longer exists."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def get_tripwire_status() -> dict:
    """Returns the operational status of the Digital Tripwire subsystem."""
    now = datetime.datetime.now()
    start_hour = int(os.getenv("AFTER_HOURS_START", "1"))
    end_hour = int(os.getenv("AFTER_HOURS_END", "6"))
    if start_hour < end_hour:
        is_after_hours = start_hour <= now.hour < end_hour
    else:
        is_after_hours = now.hour >= start_hour or now.hour < end_hour

    return {
        "running": _tripwire_running,
        "monitored_drives": list(_known_drives),
        "after_hours_active": is_after_hours,
        "telegram_alerts_enabled": _telegram_available
    }


def start_tripwire_daemon():
    """Starts all Tripwire sentinel sub-threads in the background."""
    global _tripwire_running
    with _lock:
        if _tripwire_running:
            return
        _tripwire_running = True

    t_usb = threading.Thread(target=_usb_monitor_loop, daemon=True, name="Tripwire-USB")
    t_proc = threading.Thread(target=_process_scanner_loop, daemon=True, name="Tripwire-Proc")
    t_sentry = threading.Thread(target=_after_hours_sentry_loop, daemon=True, name="Tripwire-Sentry")

    t_usb.start()
    t_proc.start()
    t_sentry.start()

    print("[Tripwire Engine] 🛡️ Digital Tripwire & Cyber Sentinel active.")


def stop_tripwire_daemon():
    """Stops the Tripwire daemon."""
    global _tripwire_running
    with _lock:
        _tripwire_running = False
    print("[Tripwire Engine] Stopped.")
