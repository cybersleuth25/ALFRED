"""
Working inside other apps: read what is on a window, click a button by its name, type into a box.

Uses Windows UI Automation, the interface screen readers use. It knows a button by its label, so it
is exact where clicking screen coordinates guessed from a picture is not, and takes milliseconds.
"""

import ctypes
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from ctypes import wintypes

from tools import pc_tools

# UI Automation objects belong to the thread that made them, so one thread does all of it
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ui-automation")
_TIMEOUT = 10
_TYPES = {50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "text box", 50005: "link", 50007: "item", 50011: "menu",
          50013: "option", 50019: "tab", 50024: "tree item", 50030: "document", 50031: "button", 50026: "group", 50029: "row"}
_CLICKABLE = [50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50019, 50024, 50030, 50031]
_NAME, _TYPE, _RECT, _ENABLED, _OFFSCREEN, _PASSWORD, _AUTOID = 30005, 30003, 30001, 30010, 30022, 30019, 30011
_BROWSERS = {"chrome", "msedge", "brave", "firefox", "opera", "whatsapp.root", "discord", "telegram", "outlook", "olk", "slack", "teams", "ms-teams"}

# Where Enter sends what was typed to someone
CHAT_APPS = {"whatsapp.root", "whatsapp", "discord", "telegram", "slack", "teams", "ms-teams", "outlook", "olk", "signal", "messenger", "instagram"}

_state = {"uia": None, "items": [], "hwnd": None}

# Buttons that send, spend, destroy or agree to something
_RE_CONSEQUENTIAL = re.compile(
    r"\b(?:send|pay|buy|purchase|order|checkout|check out|subscribe|donate|transfer|withdraw|bid|book|reserve|delete|remove|uninstall|erase|format|reset|"
    r"wipe|empty|discard|don'?t save|overwrite|replace|submit|post|publish|share|tweet|reply|forward|confirm|accept|agree|allow|authori[sz]e|grant|approve|install|run|"
    r"sign out|log ?out|shut ?down|restart|turn off|disable|deactivate|unsubscribe|block|report|leave|merge|push|deploy|yes|ok|continue|proceed|call)\b", re.IGNORECASE)


def _uia():
    if _state["uia"] is None:
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        _state["uia"] = (comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation), U)
    return _state["uia"]


def _on_worker(fn, *args):
    try:
        return _worker.submit(fn, *args).result(timeout=_TIMEOUT)
    except FutureTimeout:
        return "Error: that window isn't answering."
    except Exception as e:
        return f"Error: couldn't read that window: {e}"


def _target(app: str):
    found = pc_tools.find_windows(app)
    return found[0] if found else None


def _collect(hwnd) -> list:
    """[(element, type, name, rect, enabled, password)] for everything on the window one could use."""
    auto, U = _uia()
    root = auto.ElementFromHandle(hwnd)
    wanted = [auto.CreatePropertyCondition(_TYPE, t) for t in _CLICKABLE]
    either = wanted[0]
    for c in wanted[1:]:
        either = auto.CreateOrCondition(either, c)
    condition = auto.CreateAndCondition(either, auto.CreatePropertyCondition(_OFFSCREEN, False))
    cache = auto.CreateCacheRequest()
    for prop in (_NAME, _TYPE, _RECT, _ENABLED, _PASSWORD, _AUTOID):
        cache.AddProperty(prop)
    found = root.FindAllBuildCache(4, condition, cache)            # 4 = everything below the window
    out = []
    for i in range(min(found.Length, 1500)):
        e = found.GetElement(i)
        r = e.CachedBoundingRectangle
        if r.right - r.left < 3 or r.bottom - r.top < 3:
            continue
        name = re.sub(r"\s+", " ", e.CachedName or "").strip() or (e.CachedAutomationId if e.CachedControlType == 50004 else "")
        out.append((e, e.CachedControlType, name, (r.left, r.top, r.right, r.bottom), bool(e.CachedIsEnabled), bool(e.CachedIsPassword)))
    return out


def _words(text: str) -> str:
    return re.sub(r"[^\w]+", " ", (text or "").lower()).strip()


def _best(items: list, want: str, types=None):
    """The item a person means by this name: exact, then starts with, then contains; shortest label wins."""
    want = _words(re.sub(r"\b(?:the|button|link|tab|icon|box|field|menu|checkbox|option)\b", " ", want, flags=re.IGNORECASE)) or _words(want)
    pool = [it for it in items if it[2] and it[4] and (types is None or it[1] in types)]
    for test in (lambda n: n == want, lambda n: n.startswith(want + " "), lambda n: f" {want} " in f" {n} ", lambda n: len(want) >= 4 and want in n):
        hits = [it for it in pool if test(_words(it[2]))]
        if hits:
            # A button beats a list row that merely mentions the word
            return min(hits, key=lambda it: (it[1] in (50007, 50030, 50024), len(it[2])))
    return None


def _inspect(app, find):
    w = _target(app)
    if w is None:
        return f"Error: no open window matches '{app}'."
    items = _collect(w.hwnd)
    if find:
        terms = _words(find).split()
        items = [it for it in items if any(t in _words(it[2]) for t in terms)] or items
    seen, shown = set(), []
    for it in items:
        key = (it[1], it[2])
        if it[2] and key not in seen and it[1] != 50030:
            seen.add(key)
            shown.append(it)
    # Buttons and boxes first: list rows and links can run to hundreds
    shown.sort(key=lambda it: it[1] in (50005, 50007, 50024))
    shown = shown[:45]
    _state.update(items=shown, hwnd=w.hwnd)
    if not shown:
        return f"{w.label}: nothing here can be read by name. Use analyze_screen to look at it instead."
    lines = [f"{i}. {_TYPES.get(it[1], 'item')} '{it[2][:70]}'{'' if it[4] else ' (greyed out)'}{' (password)' if it[5] else ''}" for i, it in enumerate(shown, 1)]
    return f"{w.process} window '{w.label}':\n" + "\n".join(lines)


def ui_inspect(app: str = "", find: str = "") -> str:
    """List the buttons, boxes, tabs and links on an app's window, to see what can be clicked. Not needed when the button's name is already known.

    app: app name or window title; empty for the one in front
    find: words to filter by
    """
    result = _on_worker(_inspect, app, find)
    w = _target(app)
    if w is not None and w.process in _BROWSERS:
        # A web page or a chat is other people's words
        from tools import core_tools
        core_tools.mark_tainted("ui_inspect")
    return result


def _click_point(x: int, y: int, double: bool = False):
    _pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(_pt))
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    for _ in range(2 if double else 1):
        ctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)
        ctypes.windll.user32.mouse_event(4, 0, 0, 0, 0)
    time.sleep(0.05)
    ctypes.windll.user32.SetCursorPos(_pt.x, _pt.y)


def _press(item, hwnd, double):
    element, kind, name, rect = item[:4]
    _, U = _uia()
    if not double:
        # Ask the control itself first: exact, and works even if something overlaps it
        for pattern, interface, act in ((10000, U.IUIAutomationInvokePattern, "Invoke"), (10015, U.IUIAutomationTogglePattern, "Toggle"),
                                        (10010, U.IUIAutomationSelectionItemPattern, "Select"), (10005, U.IUIAutomationExpandCollapsePattern, "Expand")):
            try:
                raw = element.GetCurrentPattern(pattern)
                if raw:
                    getattr(raw.QueryInterface(interface), act)()
                    return
            except Exception:
                continue
    pc_tools._focus(hwnd)
    _click_point((rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2, double)


def _resolve(target, app):
    """(item, hwnd, error)"""
    text = str(target).strip()
    if re.fullmatch(r"#?\d{1,2}", text) and _state["items"]:
        i = int(text.lstrip("#")) - 1
        if 0 <= i < len(_state["items"]):
            return _state["items"][i], _state["hwnd"], None
    w = _target(app)
    if w is None:
        return None, None, f"Error: no open window matches '{app}'."
    items = _collect(w.hwnd)
    item = _best(items, text)
    if item is None:
        names = [it[2] for it in items if it[2] and it[1] in (50000, 50019, 50011, 50031)][:14]
        return None, None, f"Error: nothing called '{target}' on {w.label}. Buttons there: {', '.join(n[:30] for n in names) or 'none I can read'}."
    return item, w.hwnd, None


def label_of(target) -> str:
    """What a number from the last ui_inspect stands for (used to decide whether to ask first)."""
    text = str(target).strip()
    if re.fullmatch(r"#?\d{1,2}", text):
        i = int(text.lstrip("#")) - 1
        return _state["items"][i][2] if 0 <= i < len(_state["items"]) else ""
    return text


def is_consequential(target) -> bool:
    return bool(_RE_CONSEQUENTIAL.search(label_of(target)))


def _click(target, app, double, approved):
    item, hwnd, error = _resolve(target, app)
    if error:
        return error
    if not item[4]:
        return f"Error: '{item[2]}' is greyed out."
    # Agreeing to "Submit" is not agreeing to "Submit and pay"
    if _RE_CONSEQUENTIAL.search(item[2]) and not (approved and _words(item[2]) == _words(label_of(target))):
        return f"Error: not clicked. The control is really called '{item[2][:80]}'. Call ui_click again with that exact name, so the user can be asked."
    _press(item, hwnd, double)
    time.sleep(0.25)
    front = pc_tools.find_windows("")
    return f"Clicked {_TYPES.get(item[1], 'item')} '{item[2][:80]}'." + (f" In front now: {front[0].label}." if front else "")


def ui_click(target: str, app: str = "", double: bool = False) -> str:
    """Click a button, link, tab, menu or checkbox in an app by its name.

    target: its label, or a number from ui_inspect
    app: app name or window title; empty for the one in front
    double: true to double-click
    """
    # core_tools has already asked the user if this label is consequential
    return _on_worker(_click, target, app, bool(double), is_consequential(target))


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def send_text(text: str):
    """Types text into whatever has the focus. Any language, and all at once: the old way typed 20
    characters a second and dropped anything that wasn't plain English."""
    events = []

    def key(vk, scan, flags):
        event = _INPUT(type=1)
        event.ki = _KEYBDINPUT(vk, scan, flags, 0, 0)
        events.append(event)

    for ch in text.replace("\r\n", "\n"):
        if ch in "\n\t":
            vk = 0x0D if ch == "\n" else 0x09
            key(vk, 0, 0)
            key(vk, 0, 2)
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            key(0, code, 4)
            key(0, code, 6)
    for i in range(0, len(events), 200):         # in batches, so slow apps keep up
        batch = (_INPUT * len(events[i:i + 200]))(*events[i:i + 200])
        ctypes.windll.user32.SendInput(len(batch), batch, ctypes.sizeof(_INPUT))
        time.sleep(0.01)


def _type(text, app, into, press_enter):
    w = _target(app)
    if w is None:
        return f"Error: no open window matches '{app}'."
    if not pc_tools._focus(w.hwnd):
        return f"Error: Windows wouldn't bring {w.label} to the front, so nothing was typed."
    name = ""
    if into:
        items = _collect(w.hwnd)
        box = _best(items, into, {50004, 50003, 50030}) or next((it for it in items if it[1] == 50004 and it[4]), None)
        if box is None:
            return f"Error: there's no text box called '{into}' on {w.label}."
        if box[5]:
            return "Error: that is a password box. The user should type it themselves."
        name = box[2]
        try:
            box[0].SetFocus()
        except Exception:
            r = box[3]
            _click_point((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)
        time.sleep(0.1)
    else:
        auto, _ = _uia()
        try:
            if auto.GetFocusedElement().CurrentIsPassword:
                return "Error: that is a password box. The user should type it themselves."
        except Exception:
            pass
    if ctypes.windll.user32.GetForegroundWindow() != w.hwnd:
        return f"Error: {w.label} lost the focus, so nothing was typed."
    send_text(text)
    if press_enter:
        send_text("\n")
    return f"Typed {len(text)} characters into {name + ' in ' if name else ''}{w.label}{' and pressed Enter' if press_enter else ''}."


def ui_type(text: str, app: str = "", into: str = "", press_enter: bool = False) -> str:
    """Type text into an app: brings it to the front and types into the named box.

    text: what to type
    app: app name or window title; empty for the one in front
    into: the text box's name, if there is more than one
    press_enter: true only if the user wants it sent or searched
    """
    if not text:
        return "Error: nothing to type."
    return _on_worker(_type, str(text), app, into, bool(press_enter))


def clipboard(text: str = "") -> str:
    """Read the clipboard, or copy text to it.

    text: text to copy; empty to read what is there
    """
    import pyperclip
    try:
        if text:
            pyperclip.copy(text)
            return "Copied to the clipboard."
        found = pyperclip.paste()
        return f"The clipboard holds:\n{found[:3000]}" if found.strip() else "The clipboard has no text on it."
    except Exception as e:
        return f"Error using the clipboard: {e}"
