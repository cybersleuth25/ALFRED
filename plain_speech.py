"""
Code is for screens. Asked to improve a game, a model answered with a whole web page, and he read out the tags.
Nothing that looks like code goes to the voice, the captions or what he remembers having said.
"""
import re

_RE_FENCED = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_TAG = r"</?(?:!doctype|html|head|body|meta|title|style|script|link|div|span|p|a|h[1-6]|ul|ol|li|br|hr|img|table|tr|td|th|form|input|button|label|section|main|nav|header|footer|svg|canvas|[A-Z]\w+)\b[^<>\n]*/?>"
_RE_TAG = re.compile(_TAG, re.IGNORECASE)
_RE_CODE_LINE = re.compile(
    r"^\s*(?:"
    r"(?:const|let|var)\s+[\w$\[{][^\n]*=|(?:export\s+|async\s+)*function\b[^\n]*\(|(?:async\s+)?def\s+\w+\s*\(|class\s+\w+[^\n]*[:{]\s*$|"
    r"(?:import|from)\s+[\w.{*'\"][^\n]*(?:['\"];?|\bimport\b[^\n]*)\s*$|(?:if|for|while|switch)\s*\([^\n]*\)\s*\{?\s*$|return\b[^\n]*;\s*$|#include\b|"
    r"[^\n]*[{};]\s*$(?<=[{}])|[\w$.\[\]]+\s*(?:=|\+=)\s*[^\n]*;\s*$|[\w$.]+\([^\n]*\);?\s*$|"      # x {   x = 1;   go();
    r"[\w-]+\s*:\s*[^\n]*;\s*$|[)\]}]+[;,]?\s*$|//[^\n]*$|/\*"                                      # color: red;   });   // note
    r")")


def is_code(line: str) -> bool:
    return bool(_RE_TAG.search(line) or _RE_CODE_LINE.match(line))


def code_at(text: str) -> int:
    """Where code begins in what has been written so far, -1 if it doesn't. Only finished lines are judged, except a fence or a tag."""
    marks = [m.start() for m in (re.search(r"```", text), _RE_TAG.search(text)) if m]
    at = 0
    for line in text.splitlines(keepends=True):
        if line.endswith("\n") and is_code(line.rstrip("\n")):
            marks.append(at)
            break
        at += len(line)
    return min(marks, default=-1)


def without_code(text: str) -> str:
    """The same words with the code taken out; may be nothing at all."""
    if not text:
        return ""
    text = _RE_FENCED.sub(" ", text)
    return "\n".join(line for line in text.split("\n") if not is_code(line)).strip()
