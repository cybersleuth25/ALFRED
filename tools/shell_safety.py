"""
Which terminal commands only look, and so may run without asking.

A command that changes nothing (list a folder, show the git log, see what is using a port) should
not need a "confirm": that pause is what makes an assistant feel slow. Everything else does.

This is an allow-list. A command is read-only only if every part of it is recognised; anything
unfamiliar, clever or merely unusual is treated as a change and goes to the user. Being wrong in
that direction costs one "confirm". Being wrong in the other could cost their files.
"""

import re

# Files whose contents must never be read into a model's context or run past a cloud API
_RE_SECRET_PATH = re.compile(
    r"(?:^|[\\/\s'\"*:])(?:\.env(?:\.[\w.-]+)?|\.npmrc|\.pypirc|\.netrc|_netrc|\.git-credentials|\.pgpass|id_(?:rsa|dsa|ecdsa|ed25519)[\w.]*|"
    r"credentials(?:\.\w+)?|token\.json|secrets?\.\w+|login data|cookies|web data|key4\.db|logins\.json|"
    r"consolehost_history\.txt|authorized_(?:face|voice)\.\w+|alfred_memory\.db)(?=$|[\s'\"|;,)])"
    r"|\.(?:pem|pfx|p12|ppk|keystore|jks|kdbx)\b|[\\/]\.(?:ssh|aws|gnupg|azure|kube|docker)(?:[\\/]|\b)"
    r"|[\\/](?:microsoft[\\/](?:credentials|protect|vault)|system32[\\/]config)\b", re.IGNORECASE)


def is_secret_path(path: str) -> bool:
    return bool(_RE_SECRET_PATH.search(str(path)))


# Cmdlets and aliases that only report. Get-Content is handled apart: what it reads matters.
_READ_CMDLETS = {
    "get-childitem", "gci", "ls", "dir", "get-item", "gi", "get-process", "gps", "ps", "get-service", "gsv",
    "get-date", "get-psdrive", "gdr", "get-volume", "get-disk", "get-partition", "get-physicaldisk",
    "get-computerinfo", "get-ciminstance", "gcim", "get-netipaddress", "get-netipconfiguration", "gip",
    "get-netadapter", "get-nettcpconnection", "get-netroute", "get-dnsclientserveraddress", "get-hotfix",
    "get-timezone", "get-uptime", "get-startapps", "get-appxpackage", "get-command", "gcm", "get-alias",
    "get-help", "get-location", "gl", "pwd", "get-acl", "get-filehash", "get-printer", "get-pnpdevice",
    "get-scheduledtask", "get-battery", "get-culture", "get-host", "test-path", "resolve-path", "rvpa",
    "split-path", "join-path", "whoami", "hostname", "systeminfo", "tasklist", "tree", "where.exe", "ver",
}
# Allowed only after a pipe: they shape what an earlier command reported
_SHAPERS = {
    "select-object", "select", "sort-object", "sort", "where-object", "where", "?", "measure-object", "measure",
    "group-object", "group", "format-table", "ft", "format-list", "fl", "format-wide", "fw", "out-string",
    "convertto-json", "convertto-csv", "get-unique", "gu",
}
_READERS = {"get-content", "gc", "cat", "type"}

_GIT_READ = {"status", "log", "diff", "show", "shortlog", "blame", "describe", "rev-parse", "ls-files", "whatchanged"}
_GIT_LISTING = {  # these also change things, so only their listing forms count
    "branch": re.compile(r"^(?:\s+(?:-a|-r|-v|-vv|--all|--remotes|--list|--show-current|--merged|--no-merged))*\s*$"),
    "remote": re.compile(r"^(?:\s+-v|\s+show\s+[\w.-]+)?\s*$"),
    "stash": re.compile(r"^\s+list\s*$"),
    "tag": re.compile(r"^(?:\s+(?:-l|--list))?\s*$"),
}
_RE_GIT_UNSAFE = re.compile(r"(?:^|\s)(?:--output\b|--ext-diff|--textconv|-c\b|--exec|-O\b|--no-index|--contents)", re.IGNORECASE)

# Programs that are read-only in exactly these forms
_EXTERNAL_READ = [re.compile(p, re.IGNORECASE) for p in (
    r"^(?:node|npm|npx|pnpm|yarn|python|py|pip|git|java|javac|go|cargo|rustc|dotnet|flutter|dart|code|winget|gh|docker|pwsh|gcc|ruby|php|mvn|gradle|bun|deno|uv)\s+(?:--version|-v|-version|version)$",
    r"^npm\s+(?:ls|list|outdated)(?:\s+(?:-g|--global|--depth[= ]\d+))*$",
    r"^(?:pip|python\s+-m\s+pip|py\s+-m\s+pip)\s+(?:list|freeze|show\s+[\w.-]+)(?:\s+--outdated)?$",
    r"^winget\s+(?:list|search|show)(?:\s+(?:--id|--name|--exact|-e|--upgrade-available|[\w.+-]+|0))*$",
    r"^ipconfig(?:\s+/all)?$",
    r"^netstat(?:\s+-[anobpr]+)?$",
    r"^netsh\s+wlan\s+show\s+(?:interfaces|networks|drivers)$",      # 'show profile ... key=clear' prints passwords
    r"^powercfg\s+/(?:list|l|getactivescheme|a)$",
    r"^docker\s+(?:ps|images)(?:\s+-a)?$",
    r"^gh\s+(?:pr|issue|run|repo)\s+(?:list|view|status)(?:\s+[\w#/.-]+)*$",
    r"^(?:ping|test-connection)\s+[\w.-]+$",
)]

_SAFE_ENV = r"\$env:(?:USERPROFILE|TEMP|TMP|LOCALAPPDATA|APPDATA|HOMEPATH|HOMEDRIVE|USERNAME|COMPUTERNAME|PROGRAMFILES|SYSTEMROOT|WINDIR|PUBLIC)\b"
_RE_SAFE_VARS = re.compile(rf"{_SAFE_ENV}|\$HOME\b|\$PWD\b|\$true\b|\$false\b|\$null\b|\$_(?:\.\w+)*(?!\s*\()", re.IGNORECASE)
_RE_NEVER = re.compile(
    r"[`&<>\r\n]|\$\(|@\(|::|\\\\|(?<!\$)\benv:|\b(?:cert|hklm|hkcu|variable|function|wsman):|--%|"
    r"-(?:outvariable|ov|pipelinevariable|pv|errorvariable|ev|membername|computername|cimsession|encodedcommand)\b", re.IGNORECASE)
_RE_MATH = re.compile(r"\[math\]::(?:round|floor|ceiling|max|min|abs)(?=\()", re.IGNORECASE)
_RE_CAST = re.compile(r"\[(?:int|long|double|string|decimal|datetime)\]", re.IGNORECASE)
_RE_STRING = re.compile(r"'[^']*'|\"[^\"$]*\"")
_RE_EXPRESSION = re.compile(r"^(?:[\w.\s,*/+%\-]|=)*$")
_OPERATORS = {"-gt", "-lt", "-ge", "-le", "-eq", "-ne", "-like", "-notlike", "-match", "-notmatch", "-and", "-or",
              "-not", "-contains", "-in", "-notin", "-f", "-is", "-replace", "-split", "-join"}


def _is_expression(text: str) -> bool:
    """True for arithmetic, properties and comparisons: nothing in it can be a command."""
    text = _RE_SAFE_VARS.sub("0", text)
    if "$" in text or not _RE_EXPRESSION.match(text):
        return False
    for word in re.findall(r"-?[A-Za-z][\w.-]*", text):
        if word.lower() in _OPERATORS or re.fullmatch(r"(?:kb|mb|gb|tb|S)", word, re.IGNORECASE):
            continue
        return False
    return True


def _hash_or_block_ok(body: str) -> bool:
    """The inside of {...} or @{...}: an expression, or n=..;e={..} pairs whose values are expressions."""
    for part in re.split(r"[;]", body):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"^(?:n|name|l|label|e|expression|descending|ascending|width|align|format\w*)\s*=\s*(.*)$", part, re.IGNORECASE | re.DOTALL)
        value = m.group(1) if m else part
        if not _is_expression(value):
            return False
    return True


def is_read_only(command: str) -> bool:
    """True if running this can only report something. Unsure means False."""
    text = (command or "").strip()
    if not text or len(text) > 600 or is_secret_path(text):
        return False
    text = _RE_CAST.sub("", _RE_MATH.sub("", text))
    # A string that could hide a variable or a secret path has been checked; the rest is just data
    reads_content = []
    for m in _RE_STRING.finditer(text):
        if re.search(r"\\\\|[\r\n]", m.group(0)):
            return False
    raw = text
    text = _RE_STRING.sub(lambda m: "STR" if "*" not in m.group(0) else "STR*", text)
    if _RE_NEVER.search(text) or re.search(r"[\"']", text):
        return False

    # Script blocks and calculated properties, innermost first
    while True:
        m = re.search(r"@?\{([^{}]*)\}", text)
        if not m:
            break
        # Nested parentheses inside a block are plain grouping; method calls are not allowed
        body = re.sub(r"\bSTR\*?", "0", m.group(1))
        while re.search(r"(?<![\w.])\(([^()]*)\)", body):
            inner = re.search(r"(?<![\w.])\(([^()]*)\)", body)
            if not _is_expression(inner.group(1)):
                return False
            body = body[:inner.start()] + "0" + body[inner.end():]
        if "(" in body or ")" in body or not _hash_or_block_ok(body):
            return False
        text = text[:m.start()] + "0" + text[m.end():]
    if "{" in text or "}" in text:
        return False

    # Parentheses: a sub-pipeline must itself be read-only, and nothing may be called on it
    while "(" in text:
        m = re.search(r"\(([^()]*)\)(\.\w+)?(\()?", text)
        if not m or m.group(3) or (m.start() and re.match(r"[\w.\]]", text[m.start() - 1])):
            return False
        if not (_is_expression(m.group(1)) or _pipeline_ok(m.group(1), reads_content)):
            return False
        text = text[:m.start()] + "0" + text[m.end():]
    if ")" in text:
        return False
    ok = all(_pipeline_ok(part, reads_content) for part in text.split(";") if part.strip())
    return ok and (not reads_content or not is_secret_path(raw))


def _pipeline_ok(text: str, reads_content: list) -> bool:
    if "=" in text and not re.search(r"--\w+=", text):
        return False            # an assignment
    if "$" in _RE_SAFE_VARS.sub("", text):
        return False            # a variable we know nothing about
    stages = [s.strip() for s in text.split("|")]
    if not all(stages):
        return False            # "a || b", a trailing pipe
    return all(_stage_ok(s, first=i == 0, reads_content=reads_content) for i, s in enumerate(stages))


def _stage_ok(stage: str, first: bool, reads_content: list) -> bool:
    if first and _is_expression(stage):
        return True             # an already-checked parenthesis, or sums done with one
    head, _, rest = stage.partition(" ")
    name = head.lower()
    if name in _SHAPERS:
        return not first
    if name in _READERS:
        # Only a file named outright: a wildcard or a piped list could sweep in a .env
        reads_content.append(rest)
        return first and "*" not in rest and "?" not in rest and "[" not in rest and bool(rest.strip())
    if name in _READ_CMDLETS:
        return True
    if name in ("git", "git.exe"):
        sub, _, args = rest.strip().partition(" ")
        if _RE_GIT_UNSAFE.search(" " + args) or is_secret_path(args):
            return False
        args = f" {args}" if args else ""
        if sub in _GIT_LISTING:
            return bool(_GIT_LISTING[sub].match(args))
        return sub in _GIT_READ
    return first and any(p.match(stage) for p in _EXTERNAL_READ)
