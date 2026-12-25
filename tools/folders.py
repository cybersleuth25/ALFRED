"""
Where things are on this PC, by the names people use: "downloads", "my intazaam project",
"the college folder on my desktop". Also which places he may change without going through the terminal.
"""

import ctypes
import difflib
import os
import re
import time
import uuid
from pathlib import Path

JARVIS_ROOT = Path(__file__).resolve().parent.parent
CODE_ROOT = JARVIS_ROOT.parent            # the user's projects sit beside this one
WORKSPACE = JARVIS_ROOT / "Alfred_Workspace"

# Asked of Windows, because OneDrive and settings can move them
_KNOWN = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}", "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}", "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}
_ALIASES = {"docs": "documents", "my documents": "documents", "document": "documents", "download": "downloads",
            "photos": "pictures", "picture": "pictures", "images": "pictures", "video": "videos", "movies": "videos", "songs": "music"}
SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "env", "__pycache__", "site-packages", ".next", ".cache", ".gradle",
             ".dart_tool", ".idea", ".vs", "appdata", "$recycle.bin", "system volume information", ".pytest_cache", ".mypy_cache"}
_known_cache = {}


def known(name: str):
    """Path of a standard Windows folder, or None."""
    name = _ALIASES.get(name, name)
    if name not in _KNOWN:
        return None
    if name not in _known_cache:
        path = None
        try:
            raw = ctypes.create_string_buffer(uuid.UUID(_KNOWN[name]).bytes_le, 16)
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(raw, 0, None, ctypes.byref(out)) == 0:
                path = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception:
            pass
        _known_cache[name] = path or Path.home() / name.capitalize()
    return _known_cache[name]


def user_folders() -> list:
    return [p for p in (known(n) for n in _KNOWN) if p and p.is_dir()]


def projects() -> dict:
    """{lower-case name: path} for every project folder."""
    try:
        return {e.name.lower(): Path(e.path) for e in os.scandir(CODE_ROOT) if e.is_dir() and not e.name.startswith(".")}
    except OSError:
        return {}


_titles, _worked = {}, {}          # path -> (when read, value)


def title(path) -> str:
    """What a project calls itself at the top of its README: "Hazir" lives in a folder named Muslim. "" if it doesn't say."""
    path = Path(path)
    if path == JARVIS_ROOT:
        return ""
    kept = _titles.get(path)
    if kept and time.time() - kept[0] < 600:
        return kept[1]
    found = ""
    try:
        with open(path / "README.md", encoding="utf-8", errors="ignore") as f:
            heading = next((line for _, line in zip(range(40), f) if re.match(r"#+ ", line)), "")
        words = re.sub(r"[^\w\s'&.,:()\u2014\u2013|-]", "", heading.lstrip("# ")).strip()
        words = re.split(r"\s[\u2014\u2013|-]\s|[:,(]", words)[0].strip()
        words = re.sub(r"\s+(?:website|mobile app|app|trading bot|bot|project)$", "", words, flags=re.IGNORECASE)
        found = words if 0 < len(words.split()) <= 4 else ""
    except OSError:
        pass
    _titles[path] = (time.time(), found)
    return found


def last_worked_on(path) -> float:
    """When something was last saved or committed there, near enough to put projects in order. 0 if unknown."""
    path = Path(path)
    kept = _worked.get(path)
    if kept and time.time() - kept[0] < 120:
        return kept[1]
    newest = 0.0
    try:
        with open(path / ".git" / "logs" / "HEAD", "rb") as f:
            f.seek(max(0, os.path.getsize(f.name) - 2000))
            stamp = re.search(rb"> (\d{9,11}) [+-]\d{4}", f.read().splitlines()[-1])
            newest = float(stamp.group(1)) if stamp else 0.0
    except (OSError, IndexError):
        pass
    skip = SKIP_DIRS | {"dist", "build"}
    try:
        level = [path]
        for depth in range(3):
            inside = []
            for folder in level[:60]:
                for e in os.scandir(folder):
                    if e.is_dir(follow_symlinks=False):
                        if depth < 2 and e.name.lower() not in skip and not e.name.startswith("."):
                            inside.append(e.path)
                    else:
                        newest = max(newest, e.stat().st_mtime)
            level = inside
    except OSError:
        pass
    _worked[path] = (time.time(), newest)
    return newest


def _clean(name: str) -> str:
    text = name.strip().strip("\"'").strip()
    text = re.sub(r"^(?:in(?:side)?|on|to|from|at)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:my|the|our)\s+", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+(?:folder|directory|project|repo|repository|app|code)$", "", text, flags=re.IGNORECASE).strip()


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _subfolders(depth: int = 2):
    """Folders near the top of the places people keep things."""
    level = user_folders() + ([CODE_ROOT] if CODE_ROOT.is_dir() else [])
    for _ in range(depth):
        below = []
        for base in level:
            try:
                for e in os.scandir(base):
                    if e.is_dir(follow_symlinks=False) and e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                        below.append(Path(e.path))
            except OSError:
                pass
        yield from below
        level = below


def resolve(name: str, must_exist: bool = True):
    """The folder meant by a path, a standard name, a project name or "x on my desktop". None if unknown."""
    if not name or not str(name).strip():
        return None
    text = os.path.expandvars(os.path.expanduser(str(name).strip().strip("\"'")))
    if text.startswith(("\\\\", "//")):
        return None                                  # network shares: not a folder on this PC
    if os.path.isabs(text) and len(text) > 1 and text[1] == ":":
        path = Path(os.path.normpath(text))
        return path if path.is_dir() or not must_exist else None
    low = text.lower().strip()
    if low in ("home", "home folder", "user folder", "~", "my files"):
        return Path.home()
    clean = _clean(text)
    # "Downloads\college", "college on my desktop", "college in documents"
    parts = [p for p in re.split(r"[\\/]", clean) if p]
    if len(parts) > 1 and ".." not in parts:
        base = known(parts[0].lower()) or resolve(parts[0])
        if base:
            path = base.joinpath(*parts[1:])
            return path if path.is_dir() or not must_exist else None
    m = re.match(r"^(.+?)\s+(?:folder\s+)?(?:on|in|inside)\s+(?:my\s+|the\s+)?(.+)$", text, re.IGNORECASE)
    if m:
        base = resolve(m.group(2))
        if base:
            want = _squash(_clean(m.group(1)))
            try:
                for e in os.scandir(base):
                    if e.is_dir() and _squash(e.name) == want:
                        return Path(e.path)
            except OSError:
                pass
            return None if must_exist else base / _clean(m.group(1))
    found = known(clean.lower())
    if found:
        return found
    want = _squash(clean)
    if not want:
        return None
    if want in ("alfredworkspace", "workspace"):
        return WORKSPACE
    names = projects()
    for test in (lambda k: k == want, lambda k: len(want) >= 4 and k.startswith(want), lambda k: len(want) >= 4 and want in k):
        hits = [p for n, p in names.items() if test(_squash(n))]
        if hits:
            return min(hits, key=lambda p: len(p.name))
    for path in _subfolders():
        if _squash(path.name) == want:
            return path
    # A name heard by a microphone is often one letter out: "intazam" for INTAZAAM
    close = difflib.get_close_matches(want, [_squash(n) for n in names], n=1, cutoff=0.84)
    return next((p for n, p in names.items() if close and _squash(n) == close[0]), None)


def suggest(name: str) -> str:
    close = difflib.get_close_matches(_squash(_clean(name)), [_squash(n) for n in projects()], n=3, cutoff=0.5)
    names = [p.name for n, p in projects().items() if _squash(n) in close]
    return f" Closest: {', '.join(names)}." if names else ""


def _inside(path: Path, parent: Path) -> bool:
    try:
        return path.is_relative_to(parent)
    except (OSError, ValueError):
        return False


def may_change(path) -> bool:
    """True where files may be created, moved or edited: the user's own folders and projects. Not hidden
    folders (.git, .ssh), and not JARVIS's own code, which could rewrite the rules he runs under."""
    try:
        real = Path(path).resolve()
    except (OSError, ValueError):
        return False
    if _inside(real, WORKSPACE.resolve()):
        return not {"sandbox_skills", "community_skills", "undo", "jobs", "always_allowed.json", "app_index.json"} & set(real.parts)
    if _inside(real, JARVIS_ROOT.resolve()):
        return False
    for base in user_folders() + [CODE_ROOT]:
        base = base.resolve()
        if real != base and _inside(real, base):
            return not any(part.startswith(".") for part in real.relative_to(base).parts[:-1])
    return False
