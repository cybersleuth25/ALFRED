"""
Everyday laptop commands, answered without a language model.

"Close Chrome", "what's eating my RAM", "open intazaam in VS Code": one tool settles each of these in
milliseconds, where a round trip through the model takes a second or two and uses up a call from a
small daily allowance. A pattern only counts if what it names is really there (an open window, an
installed app, a folder), so "close the deal" or "open up a bit" goes on to the model as before.
"""

import os
import re

from tools import core_tools, file_tools, folders, pc_tools

_POLITE = re.compile(r"^(?:(?:hey|ok|okay|please|can you|could you|will you|would you|jarvis|alfred|friday|just|now|bhai|yaar|quickly)[, ]+)+")
_TAIL = re.compile(r"(?:[, ]+(?:please|for me|now|right now|quickly|sir|bhai|yaar|jarvis|alfred|friday|na))+$")
_EDITORS = r"vs ?code|visual studio code|cursor|antigravity|notepad|terminal|powershell|command prompt|(?:file )?explorer"
_KIND = r"files?|downloads?|photos?|pictures?|images?|screenshots?|videos?|movies?|pdfs?|documents?|docs?|installers?|zips?|zip files?|songs?|things?|folders?"
_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5,
             "biggest": 1, "largest": 1, "newest": 1, "latest": 1, "top": 1}


def _spoken(result: str) -> str:
    text = str(result).replace("CONFIRMATION REQUIRED: ", "")
    if text.startswith("Error: "):
        text = text[7:]
        text = text[:1].upper() + text[1:]
    # Nobody wants "C:\\Users\\..." read out
    return re.sub(r"[A-Za-z]:\\(?:[^\\:*?\"<>|\n]+\\)*([^\\:*?\"<>|\n]*[^\\:*?\"<>|\n.,;])", r"\1", text)


def _run(tool: str, **kwargs):
    return lambda: _spoken(core_tools.execute_tool(tool, kwargs))


def _join(items: list) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _short(text: str) -> bool:
    return 0 < len(text.split()) <= 4


# ── Apps and windows ──

_RE_CLOSE = re.compile(r"^(?:close|quit|exit|kill|shut down|shut) (?:the |my |down )?(?P<app>.+)$")
_RE_CLOSE_HI = re.compile(r"^(?P<app>.+?) (?:ko )?(?:band|bandh|close) (?:karo|kar do|kardo|kar|kar de)$")
_RE_SIZE = re.compile(r"^(?P<act>minimi[sz]e|maximi[sz]e|restore|hide)(?: (?:the |my )?(?P<app>.+?))?$")
_RE_DESKTOP = re.compile(r"^(?:show (?:me )?(?:the |my )?desktop|(?:minimi[sz]e|hide) (?:everything|all|all (?:the |my )?windows|all of (?:them|it))|sab (?:minimize|band) kar(?:o| do))$")
_RE_SNAP = re.compile(r"^(?:put|snap|move|place) (?:the |my )?(?P<app>.+?) (?:to|on|onto) (?:the |my )?(?P<side>left|right)(?: (?:side|half))?(?: of (?:the |my )?screen)?$")
_RE_FOCUS = re.compile(r"^(?:switch to|bring up|bring|go to|focus(?: on)?|show me|show) (?:the |my )?(?P<app>.+?)(?: (?:to the front|up|window|app))?$")
_RE_WINDOWS = re.compile(r"^(?:what(?:'s| is| all is)|which|what|list|show)(?: me)?(?: (?:my|the|all|all the))? ?(?:apps?|windows?|programs?)?(?: (?:are|is|do i have|i have))? ?(?:currently )?(?:open|running)(?: (?:apps?|windows?|programs?))?(?: (?:on|in) (?:my|the|this) (?:pc|laptop|computer|screen))?$")


def _close(app: str):
    low = pc_tools._tidy_name(app)
    if not _short(low) or re.search(r"\btabs?$|^(?:all|every\w*|it all)\b", low) or low in ("it", "up", "that", "down", "pc", "laptop", "computer", "system"):
        return None
    if pc_tools.find_windows(low, by_title=False) or pc_tools._running(pc_tools._PROCESS_ALIASES.get(low, low)):
        return _run("close_app", name=low)
    return (lambda: f"{app.strip().title()} isn't open.") if len(low) > 3 and pc_tools.find_app(low) else None


def _windows_open():
    names = list(dict.fromkeys(pc_tools._friendly(w.process) if w.process != "applicationframehost" else w.title
                               for w in pc_tools.list_windows() if not pc_tools._is_own(w)))
    names = [n.split(".")[0].capitalize() if n.islower() else n for n in names]
    return f"You have {_join(names[:8])} open." if names else "Nothing is open."


# ── Opening things ──

_RE_OPEN_WITH = re.compile(rf"^(?:open|launch|start|show(?: me)?) (?:up )?(?:the |my )?(?P<what>.+?) (?:in|with|using|on) (?:the |a )?(?P<app>{_EDITORS})$")
_RE_TERMINAL_AT = re.compile(r"^(?:open|start|launch) (?:a |the )?(?:terminal|powershell|command prompt) (?:in|at|inside|for) (?:the |my )?(?P<what>.+)$")
_RE_OPEN = re.compile(r"^(?P<verb>open|launch|start|kholo) (?:up )?(?P<what>.+)$")
_RE_OPEN_HI = re.compile(r"^(?P<what>.+?) (?:kholo|khol do|kholdo|khol|open karo|open kar do|chalu karo)$")
_RE_OPEN_NTH = re.compile(rf"^(?:open|show(?: me)?|play) (?:the )?(?P<n>{'|'.join(_ORDINALS)})(?: (?:one|file|result|{_KIND}))?$")
_RE_UPDATES = re.compile(r"^(?:check (?:for )?|open |are there (?:any )?)(?:windows|system|pc|laptop) updates?$")


def _open(what: str, verb: str = "open"):
    what = what.strip()
    low = pc_tools._tidy_name(what)
    if not low or len(low.split()) > 5 or low.endswith((" tab", " tabs")) or re.search(r" (?:and|then) ", what):
        return None
    if pc_tools._is_url(what) or low in pc_tools._SETTINGS or low in pc_tools._WEB_APPS:
        return _run("open_item", target=what)
    says_folder = re.search(r"\b(?:folder|directory|project|repo)\b", what)
    folder = folders.resolve(what) if says_folder or folders.known(folders._clean(what).lower()) else None
    if folder:
        return _run("open_item", target=what)
    if says_folder:
        return None                     # a folder he can't place: the model can look for it
    app = pc_tools.find_app(low)
    if app:
        return _run("open_item", target=low)
    if verb == "open" and folders.resolve(what):
        return _run("open_item", target=what)
    return None


# ── The machine ──

_RE_RAM = re.compile(r"\b(?:ram|memory)\b.*\b(?:usage|use|using|used|left|free|full|eating|taking|hogging|consum\w+)\b|\b(?:usage|using|eating|taking|hogging|consum\w+|how much|free)\b.*\b(?:ram|memory)\b")
_RE_CPU = re.compile(r"\b(?:cpu|processor)\b.*\b(?:usage|use|using|load|busy)\b|\b(?:using|eating|taking|hogging)\b.*\b(?:cpu|processor)\b|^(?:check )?(?:cpu|processor)(?: usage)?$")
_RE_DISK = re.compile(r"\b(?:storage|disk space|disk|hard drive|c drive|ssd)\b.*\b(?:left|free|full|remaining|have|available|usage|used|status)\b|\b(?:how much|free|check)\b.*\b(?:storage|disk space|(?:free )?space (?:is |do i have )?(?:left|free|on my)|space do i have)\b|^storage$")
_RE_NET = re.compile(r"^(?:what(?:'s| is)|tell me|show me|check|get) (?:my |the )?(?:local )?ip(?: address)?$|\b(?:what|which) (?:wi-?fi|network) (?:am i|is (?:this|my))\b|^(?:am i|is (?:the|my) (?:wi-?fi|internet|laptop|pc)) (?:online|connected|working)(?: to (?:the )?(?:wi-?fi|internet))?$")
_RE_UP = re.compile(r"\bhow long has (?:my|the|this) (?:pc|laptop|computer|system) been (?:on|up|running)\b|^(?:what(?:'s| is) (?:my|the) )?(?:system )?uptime$")
_RE_PORT = re.compile(r"\b(?:what|who|which|is|check|anything|something|show)\b.*\bport (?P<n>\d{2,5})\b(?! .*\b(?:kill|stop|free up|close)\b)")


def _status(about: str):
    return _run("system_status", about=about)


# ── Files ──

_RE_TOP_FILES = re.compile(
    rf"^(?:what(?:'s| is| are|re)|show(?: me)?|find(?: me)?|list|which(?: is| are)?|tell me|get)?(?: me)? ?(?:the |my )*(?P<n>\d+ )?(?P<sort>biggest|largest|latest|newest|recent|most recent|last|oldest)"
    rf" (?P<n2>\d+ )?(?P<kind>{_KIND})(?: (?:in|on|from|inside) (?:my |the )?(?P<where>.+?))?(?: folder)?$")
_RE_DOWNLOADED = re.compile(r"^what (?:did i|have i|was) (?:just |last )?download(?:ed)?(?: (?P<when>today|yesterday|recently|this week|last))?$")
_RE_FIND = re.compile(
    rf"^(?:find|locate|where(?:'s| is| are)|look for|search for|get me|show me|do i have)(?: me)? (?:my |the |a |any |that )?(?P<what>[\w .&'-]+?) (?P<kind>files?|folders?|pdfs?|documents?|docx?|photos?|images?|videos?|zips?|presentations?|spreadsheets?)"
    rf"(?: (?:in|on|from) (?:my |the |this )?(?P<where>.+?))?$")
# Things people keep as files, so no need to say "file"
_RE_FIND_OWN = re.compile(r"^(?:find|locate|where(?:'s| is| are)|look for) my (?:latest |new |old )?(?P<what>resume|cv|bio ?data|marksheet|certificates?|thesis|portfolio|cover letter|transcript|ppt)$")
_RE_FIND_HERE = re.compile(r"^(?:find|locate|where(?:'s| is| are)|look for|search for) (?:my |the |a )?(?P<what>[\w .&'-]+?) (?:on|in) (?:my |the |this )(?P<where>pc|laptop|computer|system|downloads|desktop|documents|pictures|videos)(?: folder)?$")
_RE_UNDO = re.compile(r"^undo (?:that|it|this|the last (?:one|thing|change|move)|(?:the |that )?(?:move|rename|edit|copy|file change))$")
_ANYWHERE = {"pc", "laptop", "computer", "system", "my pc", "my laptop"}


def _file_line(line: str) -> str:
    """'1. C:\\...\\a.pdf | 3 KB | 09 Nov' -> 'a.pdf, 3 KB, from 09 Nov'"""
    parts = [p.strip() for p in re.sub(r"^\d+\. ", "", line).split(" | ")]
    name = os.path.splitext(os.path.basename(parts[0].rstrip("\\")))[0].replace("_", " ")
    size = parts[1] if len(parts) > 2 else ""
    return name + (f", {size}" if size and size != "folder" else "") + (f", from {parts[-1]}" if len(parts) > 1 else "")


def _files(lead: str, **query):
    def go():
        result = str(core_tools.execute_tool("find_files", query))
        lines = [ln for ln in result.splitlines() if re.match(r"\d+\. ", ln)]
        if not lines:
            return _spoken(result.splitlines()[0])
        folder_of = os.path.basename(os.path.dirname(re.sub(r"^\d+\. ", "", lines[0]).split(" | ")[0]))
        if len(lines) == 1:
            return f"{lead} {_file_line(lines[0])}, in {folder_of}."
        return f"{lead} {_join([_file_line(ln) for ln in lines[:3]])}."
    return go


def _find(what: str, kind: str, where: str):
    where = "" if not where or where in _ANYWHERE else where
    if where and folders.resolve(where) is None:
        return None
    if not _short(what) or re.search(r"\b(?:biggest|largest|online|good|best|free|some|near|new)\b", what):
        return None
    kind = "" if kind.startswith("file") else kind
    return _files("I found", name=what, kind=kind, folder=where, limit=5)


def match(text: str):
    """A function that does it and returns what to say, or None if this isn't one of these commands."""
    low = _TAIL.sub("", _POLITE.sub("", re.sub(r"\s+", " ", text.lower().strip(" .?!,")))).strip()
    if not low or len(low) > 110:
        return None

    m = _RE_OPEN_NTH.match(low)
    if m:
        shown = file_tools.recent_paths()
        n = _ORDINALS[m["n"]]
        return _run("open_item", target=str(n)) if n <= len(shown) else None
    if _RE_DESKTOP.match(low):
        return _run("manage_window", action="show_desktop")
    if _RE_WINDOWS.match(low):
        return _windows_open
    m = _RE_SIZE.match(low)
    if m:
        app = m["app"] or ""
        if app and not pc_tools.find_windows(app):
            return None
        return _run("manage_window", action="minimize" if m["act"] == "hide" else m["act"], app=app) if app or m["act"] != "hide" else None
    m = _RE_SNAP.match(low)
    if m and pc_tools.find_windows(m["app"]):
        return _run("manage_window", action=m["side"], app=m["app"])
    m = _RE_CLOSE.match(low) or _RE_CLOSE_HI.match(low)
    if m:
        return _close(m["app"])
    if _RE_UPDATES.match(low):
        return _run("open_item", target="windows update")
    m = _RE_OPEN_WITH.match(low) or _RE_TERMINAL_AT.match(low)
    if m:
        what = m["what"]
        if folders.resolve(what):
            return _run("open_item", target=what, app=m.groupdict().get("app") or "terminal")
        return None
    m = _RE_OPEN.match(low) or _RE_OPEN_HI.match(low)
    if m:
        return _open(m["what"], m.groupdict().get("verb") or "open")
    m = _RE_FOCUS.match(low)
    if m and _short(m["app"]) and not re.search(r"\btabs?$", m["app"]) and pc_tools.find_windows(m["app"]) and \
            (not low.startswith("show") or pc_tools.find_app(m["app"])):
        return _run("manage_window", action="focus", app=m["app"])

    m = _RE_PORT.search(low)
    if m:
        return _run("system_status", port=int(m["n"]))
    if not re.match(r"(?:why|how (?:do|can|to|does)|fix|free up|clear|clean|increase|upgrade|explain|kill|stop)\b", low) and len(low.split()) <= 12:
        hindi = re.search(r"\b(?P<what>ram|storage|space|memory)\b.*\b(?:kitn[aie]|bach[aie])\b|\bkitn[aie]\b.*\b(?P<what2>ram|storage|space|memory)\b", low)
        if hindi:
            return _status("memory" if (hindi["what"] or hindi["what2"]) in ("ram", "memory") else "storage")
        for pattern, about in ((_RE_RAM, "memory"), (_RE_CPU, "cpu"), (_RE_DISK, "storage"), (_RE_NET, "network"), (_RE_UP, "uptime")):
            if pattern.search(low):
                return _status(about)

    if _RE_UNDO.match(low):
        return _run("undo_file_change") if file_tools.changed_recently() else None
    m = _RE_DOWNLOADED.match(low)
    if m:
        return _files("Your latest downloads are", folder="downloads", sort="recent", kind="file", limit=3)
    m = _RE_TOP_FILES.match(low)
    if m and m["sort"] != "oldest":
        kind, where = m["kind"], m["where"] or ""
        if kind.startswith("download"):
            where, kind = where or "downloads", "file"
        kind = "file" if kind.startswith(("file", "thing")) else kind
        where = "" if where in _ANYWHERE else where
        if where and folders.resolve(where) is None:
            return None
        if not where and kind == "file" and not re.search(r"\b(?:pc|laptop|computer|files?)\b", low):
            return None
        big = m["sort"] in ("biggest", "largest")
        count = int(m["n"] or m["n2"] or 3)
        one = not kind.endswith("s") and kind != "file" or m["kind"] in ("file", "download")
        lead = ("The " + ("biggest" if big else "latest") + (f" in {where.replace(' folder', '')}" if where else "") + (" is" if one else " are"))
        return _files(lead, folder=where, sort="largest" if big else "recent", kind=kind, limit=1 if one else min(count, 10))
    m = _RE_FIND.match(low)
    if m:
        return _find(m["what"], m["kind"], m["where"] or "")
    m = _RE_FIND_OWN.match(low)
    if m:
        return _files("I found", name=m["what"], sort="recent", limit=5)
    m = _RE_FIND_HERE.match(low)
    if m:
        return _find(m["what"], "", m["where"])
    return None
