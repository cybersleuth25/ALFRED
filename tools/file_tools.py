"""
Files, the way someone asks for them: find it, read it, write it, move it, undo that.

Changes are limited to the user's own folders and projects (folders.may_change). Nothing here ever
overwrites or deletes silently: a clash gets a new name, an edit keeps a backup, a deletion goes to
the Recycle Bin, and the last few changes can be undone.
"""

import ctypes
import json
import os
import re
import shutil
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from tools import folders
from tools.shell_safety import is_secret_path

SEARCH_SECONDS = 4.0
GOOD_ENOUGH_SECONDS = 1.2                # after this long, matches in hand beat a complete list
KINDS = {
    "document": ".pdf .doc .docx .txt .rtf .odt .md .ppt .pptx .xls .xlsx .csv", "pdf": ".pdf",
    "word": ".doc .docx", "presentation": ".ppt .pptx", "spreadsheet": ".xls .xlsx .csv",
    "image": ".jpg .jpeg .png .gif .bmp .webp .svg .heic", "video": ".mp4 .mkv .avi .mov .webm",
    "audio": ".mp3 .wav .flac .m4a .ogg .aac", "archive": ".zip .rar .7z .tar .gz", "installer": ".exe .msi .apk .msix",
    "code": ".py .js .ts .tsx .jsx .html .css .json .java .c .cpp .h .cs .go .rs .dart .kt .php .sql .sh .ps1 .ipynb",
}
KINDS = {k: frozenset(v.split()) for k, v in KINDS.items()}
_KIND_ALIASES = {"photo": "image", "picture": "image", "screenshot": "image", "song": "audio", "music": "audio", "movie": "video",
                 "zip": "archive", "excel": "spreadsheet", "ppt": "presentation", "doc": "document", "setup": "installer"}

_UNDO_FILE = folders.WORKSPACE / "undo" / "changes.json"
_recent = {"at": 0.0, "paths": []}       # what the last search or listing showed, for "open the second one"


def _size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def _when(ts: float) -> str:
    d, now = datetime.fromtimestamp(ts), datetime.now()
    days = (now.date() - d.date()).days
    return f"today {d:%H:%M}" if days == 0 else "yesterday" if days == 1 else f"{d:%d %b}" if d.year == now.year else f"{d:%d %b %Y}"


def remember(paths):
    _recent.update(at=time.time(), paths=[str(p) for p in paths][:10])


def recent_paths() -> list:
    return list(_recent["paths"]) if time.time() - _recent["at"] < 15 * 60 else []


def locate(path: str, must_exist: bool = True):
    """A file named by full path, by "2" (from the last list), by folder + name, or just by name."""
    text = os.path.expandvars(os.path.expanduser(str(path or "").strip().strip("\"'")))
    if not text or text.startswith(("\\\\", "//")):
        return None
    if re.fullmatch(r"#?\d{1,2}", text):
        paths, i = recent_paths(), int(text.lstrip("#")) - 1
        return Path(paths[i]) if 0 <= i < len(paths) and os.path.exists(paths[i]) else None
    if os.path.isabs(text) and text[1:2] == ":":
        p = Path(os.path.normpath(text))
        return p if p.exists() or not must_exist else None
    head, _, tail = text.replace("\\", "/").rpartition("/")
    if ".." in head.split("/"):
        return None
    if head:
        base = folders.resolve(head, must_exist=must_exist)
        if base:
            p = base / tail
            return p if p.exists() or not must_exist else None
    elif not must_exist:
        return folders.known("documents") / tail
    for shown in recent_paths():
        if os.path.basename(shown).lower() == tail.lower():
            return Path(shown)
    hits = _search(tail, None, None, 0, 0)[0] if must_exist else []
    exact = [h for h in hits if h[0].name.lower() == tail.lower() or h[0].stem.lower() == tail.lower()]
    best = sorted(exact, key=lambda h: -h[2])
    return best[0][0] if best else None


# ── Finding ────────────────────────────────────────────────────────────────

def _walk(root: Path, test, deadline: float, depth_limit: int = 12, enough=None):
    # Nearest folders first: what people ask for is rarely ten levels down, and time may run out
    hits, stack, complete = [], deque([(str(root), 0)]), True
    while stack:
        if time.time() > deadline or (enough and enough(hits)):
            return hits, False
        base, depth = stack.popleft()
        try:
            with os.scandir(base) as entries:
                for e in entries:
                    try:
                        is_dir = e.is_dir(follow_symlinks=False)
                        if is_dir and (e.name.lower() in folders.SKIP_DIRS or e.name.startswith(".")):
                            continue
                        if test(e, is_dir):
                            st = e.stat()
                            hits.append((Path(e.path), st.st_size, st.st_mtime, is_dir))
                        if is_dir and depth < depth_limit:
                            stack.append((e.path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return hits, complete


def _search(name, root, kind, min_mb, days, want_dirs=False):
    words = [w for w in re.split(r"[\s_\-.]+", (name or "").lower()) if w]
    exts = KINDS.get(kind) if kind else None
    if kind and exts is None and re.fullmatch(r"\.?\w{1,6}", kind):
        exts = {"." + kind.lstrip(".")}
    newest = time.time() - days * 86400 if days else 0

    def test(e, is_dir):
        if want_dirs != is_dir:
            return False
        low = e.name.lower()
        if not all(w in low for w in words):
            return False
        if exts is not None and os.path.splitext(low)[1] not in exts:
            return False
        if min_mb or newest:
            st = e.stat()
            return st.st_size >= min_mb * 1048576 and st.st_mtime >= newest
        return True

    if root:
        roots = [root]
    else:
        roots = folders.user_folders() + ([folders.CODE_ROOT] if folders.CODE_ROOT.is_dir() else [])
    deadline = time.time() + SEARCH_SECONDS
    # Looking for one file by name: a folder with a hundred thousand files in it shouldn't hold up the answer
    soft, found_any = time.time() + GOOD_ENOUGH_SECONDS, []

    def enough(mine):
        if mine and not found_any:
            found_any.append(True)
        return bool(words and found_any) and time.time() > soft

    hits, complete = [], True
    with ThreadPoolExecutor(max_workers=6) as pool:
        for found, done in pool.map(lambda r: _walk(r, test, deadline, enough=enough), roots):
            hits += found
            complete = complete and done
    return hits, complete


def find_files(name: str = "", folder: str = "", kind: str = "", sort: str = "recent", min_mb: float = 0, days: int = 0, limit: int = 8) -> str:
    """Find or list files and folders by name, type, size or age. With only a folder, lists what is in it and its size. Searches the user's folders and projects if no folder is given.

    name: words in the file name, not a sentence
    folder: downloads, desktop, a project name or a path
    kind: pdf, document, image, video, audio, archive, installer, code, spreadsheet, folder, or an extension
    sort: recent, largest or name
    min_mb: only files at least this big
    days: only files changed in the last N days
    """
    root = None
    if folder and folder.strip():
        root = folders.resolve(folder)
        if root is None:
            return f"Error: I can't find a folder called '{folder}'.{folders.suggest(folder)}"
    kind = (kind or "").lower().strip().rstrip("s")
    kind = _KIND_ALIASES.get(kind, kind)
    explicit_files = kind == "file"
    kind = "" if kind in ("file", "any", "all", "") else kind
    limit = max(1, min(int(limit or 8), 25))
    min_mb, days = float(min_mb or 0), int(days or 0)
    if root and not (name or kind or min_mb or days or explicit_files) and not str(sort).lower().startswith(("large", "big", "size")):
        return _listing(root, sort, limit)
    hits, complete = _search(name, root, None if kind == "folder" else kind, min_mb, days, want_dirs=kind == "folder")
    if not hits and name and not kind:
        hits, complete = _search(name, root, None, min_mb, days, want_dirs=True)
    if not hits:
        return "Nothing matches that" + (f" in {root}" if root else " in the user's folders and projects") + ("." if complete else ", though the search ran out of time; name a folder to look deeper.")
    key = {"l": lambda h: -h[1], "b": lambda h: -h[1], "s": lambda h: -h[1], "n": lambda h: h[0].name.lower()}.get(str(sort or "r").lower()[:1], lambda h: -h[2])
    hits.sort(key=key)
    remember(h[0] for h in hits[:limit])
    total = sum(h[1] for h in hits)
    showing = f", the first {limit} by {'size' if str(sort).lower()[:1] in 'lbs' else 'name' if str(sort).lower()[:1] == 'n' else 'date'} listed here" if len(hits) > limit else ""
    out = [f"{len(hits)} match{'es' if len(hits) != 1 else ''}, {_size(total)} in all{showing}" + ("" if complete else " (search stopped early, there may be more)")]
    out += [f"{i}. {h[0]} | {'folder' if h[3] else _size(h[1])} | {_when(h[2])}" for i, h in enumerate(hits[:limit], 1)]
    return "\n".join(out)


def _listing(root: Path, sort: str, limit: int) -> str:
    entries = []
    try:
        for e in os.scandir(root):
            try:
                st = e.stat()
                entries.append((Path(e.path), st.st_size, st.st_mtime, e.is_dir()))
            except OSError:
                pass
    except OSError as e:
        return f"Error: can't open {root}: {e}"
    if not entries:
        return f"{root} is empty."
    entries.sort(key=(lambda h: h[0].name.lower()) if str(sort).lower().startswith("n") else (lambda h: -h[2]))
    dirs, files = [e for e in entries if e[3]], [e for e in entries if not e[3]]
    shown = entries[:max(limit, 15)]
    remember(e[0] for e in shown)
    out = [f"{root}: {len(dirs)} folders, {len(files)} files, {_size(sum(f[1] for f in files))} in files here. Newest first:" if not str(sort).lower().startswith("n") else f"{root}:"]
    out += [f"{i}. {e[0].name}{chr(92) if e[3] else ''} | {'' if e[3] else _size(e[1]) + ' | '}{_when(e[2])}" for i, e in enumerate(shown, 1)]
    if len(entries) > len(shown):
        out.append(f"...and {len(entries) - len(shown)} more")
    return "\n".join(out)


def search_in_files(text: str, folder: str = "", kind: str = "") -> str:
    """Find which files contain some text: code in a project, or a word in notes.

    text: exact words to look for; several alternatives separated by |
    folder: project or folder name
    kind: extension or type to limit to
    """
    if not text or not text.strip():
        return "Error: what text should I look for?"
    root = folders.resolve(folder) if folder else None
    if folder and root is None:
        return f"Error: I can't find a folder called '{folder}'.{folders.suggest(folder)}"
    kind = _KIND_ALIASES.get((kind or "").lower().rstrip("s"), (kind or "").lower().rstrip("s"))
    exts = KINDS.get(kind) or ({"." + kind.lstrip(".")} if kind else KINDS["code"] | {".txt", ".md", ".csv", ".log", ".yml", ".yaml", ".toml", ".xml", ".ini"})
    needles = [t.strip().lower() for t in text.split("|") if t.strip()] or [text.lower()]
    deadline = time.time() + SEARCH_SECONDS + 2
    candidates, _ = _search("", root, None, 0, 0)
    wanted = [h for h in sorted(candidates, key=lambda h: -h[2])
              if h[0].suffix.lower() in exts and h[1] <= 2_000_000 and not is_secret_path(str(h[0]))]

    def contains(hit):
        try:
            low = hit[0].read_bytes().lower() if time.time() < deadline else b""
        except OSError:
            return None
        return hit[0] if any(n.encode("utf-8") in low for n in needles) else None

    with ThreadPoolExecutor(max_workers=12) as pool:        # mostly waiting for the disk and the virus scanner
        matching = [p for p in pool.map(contains, wanted) if p][:60]
    found = []
    for path in matching:
        body = path.read_text(encoding="utf-8", errors="ignore")
        lines = [(n, line.strip()) for n, line in enumerate(body.splitlines(), 1) if any(t in line.lower() for t in needles)]
        # Where something is defined or set says more than where it is mentioned
        lines.sort(key=lambda ln: not _RE_DEFINES.search(ln[1]))
        found.append((path, len(lines), lines))
    if not found:
        return f"No file {'in ' + str(root) if root else 'in the user' + chr(39) + 's folders'} contains '{text}'."
    found.sort(key=lambda f: (bool(re.search(r"[\\/](?:tests?|dist|build|docs?)[\\/]|[\\/]test_|\.(?:md|lock|log)$", str(f[0]), re.I)), not _RE_DEFINES.search(f[2][0][1])))
    remember(f[0] for f in found)
    out = [f"{len(found)} file(s) contain it, likeliest first:"]
    for path, count, lines in found[:12]:
        out.append(f"{path} ({count} lines)")
        out += [f"  {n}: {line[:130]}" for n, line in lines[:2]]
    if len(found) > 12:
        out.append("Also in: " + ", ".join(f[0].name for f in found[12:30]))
    return "\n".join(out)


_RE_DEFINES = re.compile(r"^(?:export |public |private |async |static |const |let |var )*(?:def|class|function|interface|type|struct|enum)\b|^[\w.\[\]\"']+\s*(?::[^=]+)?=[^=]|^(?:const|let|var)\b", re.I)


# ── Reading ────────────────────────────────────────────────────────────────

def came_from_outside(path) -> bool:
    """True for a file someone else wrote: Windows tags downloads with where they came from."""
    p = Path(path)
    try:
        with open(f"{p}:Zone.Identifier", encoding="utf-8", errors="ignore") as f:
            if re.search(r"ZoneId\s*=\s*[34]", f.read(400)):
                return True
    except OSError:
        pass
    downloads = folders.known("downloads")
    return bool(downloads) and folders._inside(p.resolve(), downloads.resolve())


def _document_text(p: Path) -> str:
    ext = p.suffix.lower()
    if ext == ".pdf":
        import PyPDF2
        with open(p, "rb") as f:
            pages = PyPDF2.PdfReader(f).pages
            return "\n".join((page.extract_text() or "") for page in list(pages)[:40])
    if ext == ".docx":
        import docx
        return "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
    data = p.read_bytes()[:400_000]
    if b"\0" in data[:4000] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ValueError("it isn't a text file")
    return data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8", errors="replace")


def read_file(path: str, start_line: int = 1) -> str:
    """Read a text, code, PDF or Word file.

    path: full path, project/file, or a number from the last file list
    start_line: where to continue in a long file
    """
    p = locate(path)
    if p is None:
        return f"Error: I can't find '{path}'. Use find_files to look for it."
    if p.is_dir():
        return _listing(p, "recent", 15)
    if is_secret_path(str(p)):
        return f"Error: {p.name} holds passwords or keys, so I don't read it: its contents would leave this PC."
    try:
        lines = _document_text(p).splitlines()
    except Exception as e:
        return f"Error: can't read {p.name}: {e}"
    if not any(line.strip() for line in lines):
        return f"{p} has no readable text" + (" (it may be a scan)." if p.suffix.lower() == ".pdf" else ".")
    remember([p])
    start = max(1, int(start_line or 1))
    out, used = [], 0
    for n, line in enumerate(lines[start - 1:], start):
        if used + len(line) > 5000:
            out.append(f"... [stopped at line {n} of {len(lines)}; use start_line={n} for more]")
            break
        out.append(line)
        used += len(line) + 1
    return f"{p} ({len(lines)} lines)\n" + "\n".join(out)


# ── Changing ───────────────────────────────────────────────────────────────

def _load_undo() -> list:
    try:
        return json.loads(_UNDO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def changed_recently() -> bool:
    log = _load_undo()
    return bool(log) and time.time() - log[-1]["at"] < 3600


def _note_change(what: str, steps: list):
    """steps: ["move", now, before] | ["restore", path, backup] | ["remove", path]"""
    log = _load_undo()[-19:] + [{"what": what, "steps": steps, "at": time.time()}]
    _UNDO_FILE.parent.mkdir(parents=True, exist_ok=True)
    _UNDO_FILE.write_text(json.dumps(log, indent=1), encoding="utf-8")


def _free_name(target: Path) -> Path:
    n = 2
    candidate = target
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


def _denied(p) -> str:
    return (f"Error: I only change files in the user's own folders and projects, not {p}. "
            "If they really want this, use run_terminal_command, which asks them first.")


def create_file(filepath: str, content: str = "") -> str:
    """Create a new file with this content. Won't replace a file that exists: use edit_file for that.

    filepath: folder and name, e.g. desktop/notes.txt or intazaam/src/x.ts
    content: the complete text
    """
    p = locate(filepath, must_exist=False)
    if p is None:
        return f"Error: I can't tell where '{filepath}' should go. Give a folder and a file name."
    if not folders.may_change(p):
        return _denied(p)
    if p.exists():
        return f"Error: {p} already exists. Use edit_file to change it, or choose another name."
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "x", encoding="utf-8", newline="\n") as f:
            f.write(content or "")
    except OSError as e:
        return f"Error creating file: {e}"
    remember([p])
    _note_change(f"created {p.name}", [["remove", str(p)]])
    return f"Created {p} ({len((content or '').splitlines())} lines)."


def edit_file(filepath: str, find: str = "", replace: str = "") -> str:
    """Change a file that exists: swap one piece of text for another. Read it first so 'find' matches exactly. A backup is kept.

    find: exact existing text, once in the file; empty to add to the end
    replace: the new text
    """
    p = locate(filepath)
    if p is None or not p.is_file():
        return f"Error: I can't find '{filepath}'."
    if not folders.may_change(p) or is_secret_path(str(p)):
        return _denied(p)
    try:
        raw = p.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return f"Error: can't edit {p.name}: {e}"
    crlf = "\r\n" in text
    text, find, replace = text.replace("\r\n", "\n"), (find or "").replace("\r\n", "\n"), (replace or "").replace("\r\n", "\n")
    if find:
        count = text.count(find)
        if count != 1:
            return f"Error: that text appears {count} times in {p.name}; it must appear exactly once. Read the file and give a longer or exact piece."
        new = text.replace(find, replace)
    else:
        new = text + ("" if not text or text.endswith("\n") else "\n") + replace
    backup = folders.WORKSPACE / "undo" / f"{int(time.time() * 1000)}_{p.name}"
    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(raw)
        p.write_bytes((new.replace("\n", "\r\n") if crlf else new).encode("utf-8"))
    except OSError as e:
        return f"Error saving {p.name}: {e}"
    _note_change(f"edited {p.name}", [["restore", str(p), str(backup)]])
    return f"Edited {p}: {'replaced ' + str(len(find.splitlines())) + ' line(s)' if find else 'added to the end'}. A backup was kept."


def move_files(files: str, destination: str, copy: bool = False) -> str:
    """Move, copy, rename or organise files. Makes the destination folder if needed; never overwrites.

    files: a path, a pattern like "downloads/*.pdf", or several separated by |
    destination: a folder such as "desktop/college", or a new file name in the same folder to rename
    copy: true to copy instead of moving
    """
    sources = []
    for item in [s.strip() for s in str(files or "").split("|") if s.strip()]:
        if any(ch in item for ch in "*?"):
            head, _, pattern = item.replace("\\", "/").rpartition("/")
            base = folders.resolve(head) if head else None
            if base is None:
                return f"Error: which folder is '{item}' in? Write it like downloads/*.pdf."
            sources += [p for p in sorted(base.glob(pattern)) if p.is_file() and "/" not in pattern]
        else:
            p = locate(item)
            if p is None:
                return f"Error: I can't find '{item}'. Nothing was moved."
            sources.append(p)
    if not sources:
        return f"Nothing matches '{files}'. Nothing was moved."
    dest_text = str(destination or "").strip().strip("\"'")
    if not dest_text:
        return "Error: where should they go?"
    dest, rename = folders.resolve(dest_text), False
    if dest is None:
        # "report final.pdf": a new name for one file. Anything else names a folder to make.
        bare = not re.search(r"[\\/]", dest_text)
        if len(sources) == 1 and sources[0].is_file() and Path(dest_text).suffix.lower() == sources[0].suffix.lower() and sources[0].suffix:
            dest, rename = (sources[0].with_name(dest_text) if bare else locate(dest_text, must_exist=False)), True
        else:
            dest = folders.resolve(dest_text, must_exist=False)
    if dest is None:
        return f"Error: I can't tell where '{destination}' is. Say it like desktop/college."
    checks = [dest if rename else dest / "x"] + ([] if copy else sources)
    blocked = next((c for c in checks if not folders.may_change(c)), None)
    if blocked is not None:
        return _denied(blocked)
    if any(is_secret_path(str(s)) for s in sources):
        return "Error: one of those holds passwords or keys, so I leave it where it is."
    steps, moved, failed = [], [], []
    try:
        (dest.parent if rename else dest).mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"Error making {dest}: {e}"
    for src in sources:
        target = _free_name(dest if rename else dest / src.name)
        if folders._inside(target.resolve(), src.resolve()):
            failed.append(f"{src.name} (a folder can't go inside itself)")
            continue
        try:
            if copy:
                shutil.copytree(src, target) if src.is_dir() else shutil.copy2(src, target)
                steps.append(["remove", str(target)])
            else:
                shutil.move(str(src), str(target))
                steps.append(["move", str(target), str(src)])
            moved.append(target)
        except OSError as e:
            failed.append(f"{src.name} ({e.strerror or e})")
    verb = "copied" if copy else "renamed" if rename else "moved"
    if steps:
        _note_change(f"{verb} {len(moved)} file(s) to {dest.name}", steps)
        remember(moved)
    names = ", ".join(p.name for p in moved[:5]) + (f" and {len(moved) - 5} more" if len(moved) > 5 else "")
    out = f"{verb.capitalize()} {len(moved)} item(s) to {dest}: {names}." if moved else "Nothing was moved."
    return out + (f" Failed: {'; '.join(failed[:5])}." if failed else "")


def make_folder(path: str) -> str:
    """Create a folder.

    path: where and what, e.g. desktop/college
    """
    found = folders.resolve(path)
    if found:
        return f"{found} already exists."
    p = folders.resolve(path, must_exist=False) or (folders.known("desktop") / Path(path).name if path and not re.search(r"[\\/:]", path) else None)
    if p is None:
        return f"Error: I can't tell where '{path}' should go. Say it like desktop/college."
    if not folders.may_change(p):
        return _denied(p)
    try:
        p.mkdir(parents=True)
    except OSError as e:
        return f"Error making the folder: {e}"
    _note_change(f"made the folder {p.name}", [["remove", str(p)]])
    return f"Made the folder {p}."


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p), ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int), ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


def _recycle(p: Path) -> bool:
    """To the Recycle Bin. Never deletes for good: if the bin can't take it, Windows' warning counts as a no."""
    FO_DELETE, ALLOWUNDO, NOCONFIRMATION, SILENT, NOERRORUI, WANTNUKEWARNING = 3, 0x40, 0x10, 0x4, 0x400, 0x4000
    op = _SHFILEOPSTRUCTW(None, FO_DELETE, str(p) + "\0", None, ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING, 0, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted and not p.exists()


def delete_file(filepath: str) -> str:
    """Move a file or folder to the Recycle Bin.

    filepath: full path, or a number from the last file list
    """
    p = locate(filepath)
    if p is None:
        return f"Error: '{filepath}' does not exist."
    if not folders.may_change(p):
        return _denied(p)
    if any(p.resolve() == f.resolve() for f in folders.projects().values()):
        return f"Error: {p.name} is a whole project folder. The user should delete that by hand."
    return f"Moved {p} to the Recycle Bin." if _recycle(p) else f"Error: couldn't move {p.name} to the Recycle Bin; it may be open somewhere."


def undo_file_change() -> str:
    """Undo the last thing done to files: a move, copy, rename, edit or creation."""
    log = _load_undo()
    if not log:
        return "There's no file change to undo."
    last = log.pop()
    done, failed = 0, []
    for step in reversed(last["steps"]):
        try:
            if step[0] == "move":
                now, before = Path(step[1]), Path(step[2])
                if before.exists():
                    raise OSError("something else is there now")
                before.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(now), str(before))
            elif step[0] == "restore":
                shutil.copy2(step[2], step[1])
            elif step[0] == "remove":
                p = Path(step[1])
                if p.is_dir() and not any(p.iterdir()):
                    p.rmdir()
                elif p.exists() and not _recycle(p):
                    raise OSError("it's in use")
            done += 1
        except OSError as e:
            failed.append(f"{Path(step[1]).name} ({e})")
    _UNDO_FILE.write_text(json.dumps(log, indent=1), encoding="utf-8")
    return f"Undone: {last['what']}." if not failed else f"Partly undone ({done} of {len(last['steps'])}). Couldn't put back: {'; '.join(failed[:4])}."
