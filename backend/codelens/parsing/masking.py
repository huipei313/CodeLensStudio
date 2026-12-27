"""Offset-preserving masking of compiler-specific tokens that break the C/C++ grammar.

Every replacement keeps byte length and newlines, so node positions in the masked source are valid
positions in the original source.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

VOLATILE_TOKENS = {b"__IO", b"__I", b"__O", b"__IM", b"__OM", b"__IOM"}
WEAK_TOKENS = {b"__weak", b"__WEAK"}
INTERRUPT_TOKENS = {b"__interrupt", b"__irq", b"__IRQ"}
STATIC_TOKENS = {b"__STATIC_INLINE", b"__STATIC_FORCEINLINE"}
PLAIN_TOKENS = {
    b"__INLINE",
    b"__inline",
    b"__inline__",
    b"__forceinline",
    b"__FORCE_INLINE",
    b"__NO_RETURN",
    b"__PACKED",
    b"__packed",
    b"__ALIGN_BEGIN",
    b"__ALIGN_END",
    b"__RAM_FUNC",
    b"__ramfunc",
    b"__extension__",
    b"__restrict",
    b"__root",
    b"__no_init",
    b"__USED",
    b"__used",
    b"IRAM_ATTR",
    b"DRAM_ATTR",
    b"RAM_FUNC",
    b"CCMRAM",
    b"PROGMEM",
}
_TOKENS = VOLATILE_TOKENS | WEAK_TOKENS | INTERRUPT_TOKENS | STATIC_TOKENS | PLAIN_TOKENS

_TOKEN_RE = re.compile(rb"\b(?:" + b"|".join(sorted(map(re.escape, _TOKENS), key=len, reverse=True)) + rb")\b")
_ATTRIBUTE_RE = re.compile(
    rb"\b__attribute(?:__)?\s*\(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\)"
    rb"|\b__declspec\s*\([^()]*\)|\b__ALIGNED\s*\([^()]*\)"
)
_CPLUSPLUS_GUARD_RE = re.compile(
    rb"^[ \t]*#[ \t]*(?:ifdef[ \t]+__cplusplus|if[ \t]+defined[ \t]*\(?[ \t]*__cplusplus[ \t]*\)?)[^\n]*\n"
    rb"(?:[ \t]*(?:extern[ \t]+\"C\"[ \t]*\{?|\{|\})[^\n]*\n|[ \t]*\n)+"
    rb"[ \t]*#[ \t]*endif[^\n]*",
    re.MULTILINE,
)
_ISR_MACRO_RE = re.compile(rb"^[ \t]*((?:ISR|SIGNAL|CY_ISR)[ \t]*\([ \t]*(\w+)[^()\n]*\))(?=\s*\{)", re.MULTILINE)
_C51_INTERRUPT_RE = re.compile(rb"\)\s*(interrupt\s+\w+(?:\s+using\s+\d+)?)(?=\s*\{)")
_ATOMIC_BLOCK_RE = re.compile(rb"\bATOMIC_BLOCK\s*\(\s*\w+\s*\)")
_NON_NEWLINE = re.compile(rb"[^\n]")


@dataclass(slots=True)
class MaskedSource:
    data: bytes
    marks: list[tuple[int, str]] = field(default_factory=list)

    def marks_between(self, start: int, end: int) -> set[str]:
        lo = bisect.bisect_left(self.marks, (start, ""))
        found = set()
        for offset, mark in self.marks[lo:]:
            if offset >= end:
                break
            found.add(mark)
        return found


def _blank(data: bytes) -> bytes:
    return _NON_NEWLINE.sub(b" ", data)


def _classify(token: bytes) -> str:
    if token in VOLATILE_TOKENS:
        return "volatile"
    if token in WEAK_TOKENS:
        return "weak"
    if token in INTERRUPT_TOKENS:
        return "interrupt"
    if token in STATIC_TOKENS:
        return "static"
    return ""


def mask_source(source: bytes) -> MaskedSource:
    out = bytearray(source)
    marks: list[tuple[int, str]] = []

    def on_directive_line(offset: int) -> bool:
        line_start = source.rfind(b"\n", 0, offset) + 1
        return source[line_start:offset].lstrip().startswith(b"#")

    for match in _CPLUSPLUS_GUARD_RE.finditer(source):
        out[match.start() : match.end()] = _blank(match.group())
    for match in _TOKEN_RE.finditer(source):
        if on_directive_line(match.start()):
            continue
        out[match.start() : match.end()] = _blank(match.group())
        if mark := _classify(match.group()):
            marks.append((match.start(), mark))
    for match in _ATTRIBUTE_RE.finditer(source):
        if on_directive_line(match.start()):
            continue
        out[match.start() : match.end()] = _blank(match.group())
        text = match.group()
        if re.search(rb"\bweak\b|__weak__", text):
            marks.append((match.start(), "weak"))
        if re.search(rb"\b(?:interrupt|signal|__interrupt__|__signal__)\b", text):
            marks.append((match.start(), "interrupt"))
    for match in _ISR_MACRO_RE.finditer(source):
        # "ISR(vect)" becomes "v vect()" padded to the same length: a definition the grammar accepts.
        name = match.group(2)
        replacement = b"v " + name + b"()"
        span = match.group(1)
        out[match.start(1) : match.end(1)] = replacement + _blank(span[len(replacement) :])
        marks.append((match.start(1), "isr-macro"))
    for match in _C51_INTERRUPT_RE.finditer(source):
        out[match.start(1) : match.end(1)] = _blank(match.group(1))
        marks.append((match.start(1), "interrupt"))
    for match in _ATOMIC_BLOCK_RE.finditer(source):
        if on_directive_line(match.start()):
            continue
        out[match.start() : match.end()] = b"if(1)" + _blank(match.group()[5:])
        marks.append((match.start(), "atomic"))
    marks.sort()
    return MaskedSource(bytes(out), marks)
