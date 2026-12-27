"""Full-text search over the scanned files of a project.

Plain text is matched in-process. A user-written regular expression can backtrack for minutes while
holding the interpreter lock, so it runs in a child process that is stopped at the time limit.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from fnmatch import fnmatchcase
from pathlib import Path

from .errors import CodeLensError
from .paths import module_command
from .process import HIDDEN, clean_env
from .scanner import read_text

MAX_LINES = 1000
TIME_LIMIT = 15.0
_REGEX_SLOTS = threading.BoundedSemaphore(2)
_CLIP = 220
_LEAD = 60


def compile_query(query: str, regex: bool, case: bool, word: bool) -> re.Pattern[str]:
    source = query if regex else re.escape(query)
    if word:
        source = rf"(?<!\w)(?:{source})(?!\w)"
    return re.compile(source, 0 if case else re.IGNORECASE)


def _segments(line: str, pattern: re.Pattern[str]) -> list[str] | None:
    """Text around the matches of a line: plain and matched parts alternate, starting with plain."""
    spans = [m.span() for m in pattern.finditer(line) if m.end() > m.start()]
    if not spans:
        return None
    indent = len(line) - len(line.lstrip())
    start = min(indent, spans[0][0])
    if spans[0][0] - start > _LEAD:
        start = spans[0][0] - _LEAD
    stop = min(len(line), start + _CLIP)
    parts, position = [], start
    for left, right in spans:
        if left >= stop:
            break
        parts += [line[position:left], line[left : min(right, stop)]]
        position = min(right, stop)
    parts.append(line[position:stop] + ("…" if stop < len(line) else ""))
    if start > indent:
        parts[0] = "…" + parts[0]
    return parts


def scan(root: str, paths: list[str], pattern: re.Pattern[str], limit: int, seconds: float, prefilter: bool) -> dict:
    deadline = time.monotonic() + seconds
    files: list[dict] = []
    count = searched = unreadable = 0
    truncated = False
    for path in paths:
        if time.monotonic() > deadline:
            truncated = True
            break
        try:
            text = read_text(Path(root), path)
        except OSError:
            unreadable += 1
            continue
        searched += 1
        if prefilter and not pattern.search(text):
            continue
        lines = []
        for number, line in enumerate(text.split("\n"), 1):
            if number % 256 == 0 and time.monotonic() > deadline:
                truncated = True
                break
            if parts := _segments(line, pattern):
                if count == limit:
                    truncated = True
                    break
                lines.append({"line": number, "parts": parts})
                count += 1
        if lines:
            files.append({"path": path, "lines": lines})
        if truncated:
            break
    return {
        "files": files,
        "count": count,
        "searched": searched,
        "unreadable": unreadable,
        "truncated": truncated,
    }


def matches_filter(path: str, include: str) -> bool:
    """Comma separated patterns; without a wildcard a pattern matches any part of the path."""
    wanted = [part.strip().lower().replace("\\", "/") for part in include.split(",") if part.strip()]
    lowered = path.lower()
    name = lowered.rpartition("/")[2]
    return not wanted or any(
        fnmatchcase(lowered, part) or fnmatchcase(name, part) if re.search(r"[*?\[]", part) else part in lowered
        for part in wanted
    )


def search(
    root: str,
    paths: list[str],
    query: str,
    *,
    regex: bool = False,
    case: bool = False,
    word: bool = False,
    limit: int = MAX_LINES,
    seconds: float = TIME_LIMIT,
) -> dict:
    if not query.strip():
        raise CodeLensError("请输入要搜索的内容。")
    if "\n" in query or "\r" in query:
        raise CodeLensError("全文搜索按行匹配，请不要输入换行。")
    try:
        pattern = compile_query(query, regex, case, word)
    except re.error as error:
        raise CodeLensError(f"正则表达式无效：{error}") from error
    if not regex:
        return scan(root, paths, pattern, limit, seconds, True)
    if not _REGEX_SLOTS.acquire(timeout=min(seconds, 5.0)):
        raise CodeLensError("当前正在执行其他正则搜索，请稍候再试。", 429)
    request = {"root": root, "paths": paths, "query": query, "case": case, "word": word, "limit": limit}
    try:
        child = subprocess.run(
            module_command("text_search"),
            input=json.dumps({**request, "seconds": seconds}).encode(),
            capture_output=True,
            timeout=seconds + 3,
            check=True,
            env=clean_env(),
            creationflags=HIDDEN,
        )
        return json.loads(child.stdout)
    except subprocess.TimeoutExpired as error:
        raise CodeLensError("这个正则表达式耗时过长，已停止。请写得更具体，或限定文件范围。", 408) from error
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        raise CodeLensError("正则搜索没有完成，请重试。", 500) from error
    finally:
        _REGEX_SLOTS.release()


def main() -> None:
    task = json.loads(sys.stdin.buffer.read())
    pattern = compile_query(task["query"], True, task["case"], task["word"])
    result = scan(task["root"], task["paths"], pattern, task["limit"], task["seconds"], False)
    sys.stdout.buffer.write(json.dumps(result).encode())


if __name__ == "__main__":
    main()
