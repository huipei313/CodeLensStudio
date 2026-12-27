"""Read-only directory scanning. Nothing in this module ever opens a file for writing."""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILE_BYTES = 4 * 1024 * 1024

EXCLUDED_DIRS = {"node_modules", "__pycache__", "venv", "site-packages"}

EXTENSION_LANGUAGE = {
    ".c": "c",
    ".h": "header",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".ipp": "cpp",
    ".inl": "cpp",
    ".ino": "cpp",
    ".py": "python",
    ".pyw": "python",
    ".java": "java",
    ".s": "asm",
    ".asm": "asm",
}

_CPP_HEADER_HINT = re.compile(
    r"^\s*(?:class\s+\w+|namespace\b|template\s*<|public\s*:|private\s*:|protected\s*:|using\s+\w+)|\bstd::",
    re.MULTILINE,
)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)


@dataclass(slots=True)
class ScannedFile:
    path: str
    size: int
    mtime_ns: int
    kind: str


@dataclass(slots=True)
class ScanResult:
    files: list[ScannedFile] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    ignored_dirs: list[str] = field(default_factory=list)


def long_path(path: Path | str) -> str:
    """Return a path usable beyond the 260 character limit on Windows."""
    text = os.path.abspath(path)
    if sys.platform != "win32" or text.startswith("\\\\?\\"):
        return text
    if text.startswith("\\\\"):
        return "\\\\?\\UNC\\" + text[2:]
    return "\\\\?\\" + text


def scan_directory(root: Path) -> ScanResult:
    result = ScanResult()
    base = long_path(root)

    def on_error(error: OSError) -> None:
        name = os.path.relpath(error.filename, base) if error.filename else "?"
        result.skipped.append({"path": name.replace(os.sep, "/"), "reason": "目录无法访问"})

    for current, dirs, files in os.walk(base, followlinks=False, onerror=on_error):
        rel_dir = os.path.relpath(current, base).replace(os.sep, "/")
        prefix = "" if rel_dir == "." else rel_dir + "/"
        kept = []
        for name in sorted(dirs):
            if name.startswith(".") or name.lower() in EXCLUDED_DIRS:
                result.ignored_dirs.append(prefix + name)
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(files):
            kind = EXTENSION_LANGUAGE.get(os.path.splitext(name)[1].lower())
            if kind is None:
                continue
            rel = prefix + name
            full = os.path.join(current, name)
            if os.path.islink(full):
                result.skipped.append({"path": rel, "reason": "符号链接"})
                continue
            try:
                stat = os.stat(full)
            except OSError:
                result.skipped.append({"path": rel, "reason": "文件无法访问"})
                continue
            if stat.st_size > MAX_FILE_BYTES:
                result.skipped.append({"path": rel, "reason": f"超过 {MAX_FILE_BYTES // 1024 // 1024} MB"})
                continue
            result.files.append(ScannedFile(rel, stat.st_size, stat.st_mtime_ns, kind))
    return result


def decode(raw: bytes) -> str:
    """Decode source bytes and normalise newlines so line numbers match the editor."""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text(root: Path, rel_path: str) -> str:
    with open(long_path(Path(root) / rel_path), "rb") as handle:
        return decode(handle.read())


def content_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()


def resolve_language(kind: str, text: str) -> str:
    """Headers are C unless their code clearly uses C++ constructs."""
    if kind != "header":
        return kind
    return "cpp" if _CPP_HEADER_HINT.search(_BLOCK_COMMENT.sub(" ", text)) else "c"
