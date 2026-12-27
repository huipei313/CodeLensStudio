"""Per-file fact extraction. Results are plain dictionaries so they can be cached as JSON."""

from __future__ import annotations

import re
import sys

PARSER_VERSION = 4

_ASM_COMMENT = re.compile(r"/\*.*?\*/|[;@][^\n]*|//[^\n]*", re.DOTALL)
_ASM_VECTOR = re.compile(r"^\s*(?:\w+:?\s+)?(?:DCD|DC32|\.word|\.long)\s+([A-Za-z_]\w*)", re.MULTILINE | re.IGNORECASE)


def _extract_assembly(text: str) -> dict:
    vectors = dict.fromkeys(_ASM_VECTOR.findall(_ASM_COMMENT.sub("", text)))
    return {**empty_facts(), "vectors": list(vectors)}


def empty_facts() -> dict:
    return {
        "functions": [],
        "types": [],
        "macros": [],
        "globals": [],
        "includes": [],
        "toplevel_calls": [],
        "fnptr_assigns": [],
        "has_errors": False,
    }


def extract_facts(text: str, language: str) -> dict:
    # Long else-if chains and concatenated expressions nest deeper than the default limit.
    if sys.getrecursionlimit() < 20000:
        sys.setrecursionlimit(20000)
    if language in ("c", "cpp"):
        from .c_family import extract_c_family

        facts = extract_c_family(text, language)
    elif language == "python":
        from .python_lang import extract_python

        facts = extract_python(text)
    elif language == "java":
        from .java_lang import extract_java

        facts = extract_java(text)
    elif language == "asm":
        facts = _extract_assembly(text)
    else:
        raise ValueError(f"unsupported language: {language}")
    facts["language"] = language
    facts["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
    return facts
