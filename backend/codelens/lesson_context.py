"""Rebuild only the visible execution slice from the local scan."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .errors import CodeLensError
from .graph import Function, ProjectGraph
from .parsing.c_family import CFamilyExtractor, _squash
from .parsing.python_lang import PythonExtractor
from .scanner import content_hash, read_text
from .slicer import DEFAULT_DEPTH, DEFAULT_MAX_NODES, build_slice
from .store import Store
from .svd import load_device
from .views import function_variables, get_function
from .workspace import Workspace

MAX_CONTEXT_BYTES = 256 * 1024
MAX_CONTEXT_LINES = 12_000
NodeKey = Annotated[str, Field(pattern=r"^0(?:\.[0-9]+)*$", max_length=1024)]


class SliceSpec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    function: str = Field(min_length=1, max_length=4096)
    depth: int = Field(default=DEFAULT_DEPTH, ge=1, le=20)
    expand: list[NodeKey] = Field(default_factory=list, max_length=DEFAULT_MAX_NODES)
    collapsed: list[NodeKey] = Field(default_factory=list, max_length=DEFAULT_MAX_NODES)


def _verified_text(workspace: Workspace, name: str, index: dict) -> str:
    stale = CodeLensError("切片对应的源文件已变化或不可读取，请重新分析项目。", 409)
    row = index.get(name)
    if not row or name not in workspace.facts or workspace.stamps[name] != (row["size"], row["mtime_ns"]):
        raise stale
    try:
        root = workspace.root.resolve(strict=True)
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root) or path != root / name or not path.is_file():
            raise stale
        if path.stat().st_size != row["size"]:
            raise stale
        text = read_text(root, name)
    except (OSError, RuntimeError) as error:
        raise stale from error
    if content_hash(text) != row["hash"]:
        raise stale
    return text


def _c_sources(text: str, functions: list[Function]) -> dict[str, list[str]]:
    # M1 stores line ranges. Recover byte boundaries so adjacent one-line definitions stay private.
    parser = CFamilyExtractor(text, functions[0].language)
    wanted = {(f.facts["start"], f.facts["end"], f.facts["signature"]): f.id for f in functions}
    found = {}
    stack = [parser.tree.root_node]
    while stack:
        node = stack.pop()
        if node.type != "function_definition":
            stack.extend(node.named_children)
            continue
        body = node.child_by_field_name("body")
        if body is None:
            continue
        outer = node.parent if node.parent.type == "template_declaration" else node
        signature = _squash(parser.source[outer.start_byte : body.start_byte].decode(), 240)
        key = parser.line(outer), parser.end_line(node), signature
        if key not in wanted:
            continue
        fid = wanted[key]
        if fid in found or not body.child_count or body.child(body.child_count - 1).is_missing:
            raise CodeLensError("无法唯一确定函数的源码边界，请检查语法后重新分析。", 409)
        offset = outer.start_byte - outer.start_point.column
        if parser.masked.data[offset : outer.start_byte].strip():
            offset = outer.start_byte
        found[fid] = parser.source[offset : node.end_byte].decode().split("\n")
    return found


def _python_source(text: str, function: Function, definitions: list[dict]) -> list[str]:
    facts = function.facts
    start, end = facts["start"], facts["end"]
    lines = text.split("\n")[start - 1 : end]
    if function.name == "<module>":
        # The synthetic module entry spans the entire file. Only its top-level calls are evidence.
        parser = PythonExtractor(text)
        calls = []
        for call in facts["calls"]:
            point = (call["line"] - 1, call["col"] - 1)
            node = parser.tree.root_node.descendant_for_point_range(point, point)
            while node and node.type != "call":
                node = node.parent
            if node is None:
                raise CodeLensError("无法定位模块入口调用，请选择具体函数。", 409)
            calls.append(node)
        lines = [""] * len(lines)
        covered = 0
        for node in sorted(calls, key=lambda n: (n.start_byte, -n.end_byte)):
            if node.start_byte < covered:
                continue
            covered = node.end_byte
            for i, part in enumerate(parser.text(node).split("\n"), node.start_point.row):
                lines[i] = f"{lines[i]}; {part}" if lines[i] else part
        return lines
    if function.name == "__main__" and facts["signature"].startswith("if "):
        parser = PythonExtractor(text)
        guard = parser.tree.root_node.named_descendant_for_point_range((start - 1, 0), (start - 1, 0))
        block = guard.child_by_field_name("consequence") if guard else None
        if block is None:
            raise CodeLensError("无法定位入口条件，请选择具体函数。", 409)
        for line in range(parser.end_line(block) + 1, end + 1):
            lines[line - start] = ""
    for other in definitions:
        if start < other["start"] <= other["end"] <= end:
            for line in range(other["start"], other["end"] + 1):
                lines[line - start] = ""
    return lines


_CHAIN = re.compile(r"\b[A-Za-z_]\w*(?:\s*\[\s*\d+\s*\])?(?:\s*(?:->|\.)\s*\w+(?:\s*\[\s*\d+\s*\])?)+")
_NON_CODE = re.compile(r"""/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' """, re.DOTALL | re.VERBOSE)


def _compact(name: str) -> str:
    return re.sub(r"[\s\[\]]", "", name.replace("->", ".")).upper()


def _registers(device: dict | None, sources: list[dict]) -> list[dict]:
    if not device:
        return []
    accesses = {
        _compact(match)
        for source in sources
        for match in _CHAIN.findall(_NON_CODE.sub(" ", "\n".join(source["lines"])))
    }
    matches = []
    for peripheral in device["peripherals"]:
        for reg in peripheral["registers"]:
            if _compact(f"{peripheral['name']}.{reg['name']}") not in accesses:
                continue
            fields = [
                {
                    **{k: field[k] for k in ("name", "offset", "width", "access", "modified", "readAction")},
                    "enums": [{k: e[k] for k in ("name", "value", "mask")} for e in field["enums"]],
                }
                for field in reg["fields"]
            ]
            matches.append(
                {
                    "peripheral": peripheral["name"],
                    "base": peripheral["base"],
                    "fields": fields,
                    **{
                        k: reg[k]
                        for k in ("name", "offset", "size", "access", "reset", "modified", "readAction")
                    },
                }
            )
    return matches


def _globals(graph: ProjectGraph, function: Function, lines: list[str]) -> list[dict]:
    # Graph-level R/W tracks the pointer, whereas a register lesson needs the pointee.
    pointees = defaultdict(list)
    for access in function.facts["accesses"]:
        if access.get("deref") and access.get("path"):
            pointees[f"{access['name']}.{access['path']}"].append(access)
    result = []
    for var in function_variables(graph, function, include_sides=False):
        if function.name == "<module>":
            symbol = var["name"].partition(".")[0]
            for mode in ("read", "write"):
                var[mode] = [n for n in var[mode] if symbol in lines[n - function.facts["start"]]]
            if not var["read"] and not var["write"]:
                continue
        if original := pointees.get(var["name"]):
            var["write"] = sorted({a["line"] for a in original if "w" in a["rw"]})
            var["read"] = sorted({a["line"] for a in original if a["rw"] != "w"})
        result.append(var)
    return result


_STEP_FIELDS = (
    "key",
    "name",
    "qualname",
    "file",
    "start",
    "end",
    "signature",
    "call_lines",
    "link",
    "via",
    "critical",
)


def _too_large(actual_bytes: int | None = None) -> CodeLensError:
    limit_kb = max(1, (MAX_CONTEXT_BYTES + 1023) // 1024)
    if actual_bytes is not None:
        actual_kb = max(1, (actual_bytes + 1023) // 1024)
        return CodeLensError(
            f"切片上下文过大（约 {actual_kb} KB，上限 {limit_kb} KB），请收起部分分支、降低深度或选择更小的入口。",
            413,
        )
    return CodeLensError(
        f"切片上下文过大（上限 {limit_kb} KB），请收起部分分支、降低深度或选择更小的入口。",
        413,
    )


def _compact_size(context: dict) -> int:
    return len(json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode())


def build_context(workspace: Workspace, store: Store, spec: SliceSpec) -> dict:
    graph = workspace.graph
    get_function(graph, spec.function)
    tree = build_slice(graph, spec.function, workspace.hidden, spec.depth, expand=frozenset(spec.expand))
    collapsed = set(spec.collapsed)
    steps, sources, variables = [], [], []
    by_file = defaultdict(list)
    source_ids = {}
    pending = [tree["root"]]
    while pending:
        node = pending.pop()
        if node["external"]:
            continue
        fid, key = node["function"], node["key"]
        if fid not in source_ids:
            source_ids[fid] = len(sources)
            sources.append({k: node[k] for k in ("file", "start", "end")})
            by_file[node["file"]].append(graph.functions[fid])
        steps.append(
            {
                **{k: node[k] for k in _STEP_FIELDS},
                "inferred": node["inferred"] or node["link"] == "macro",
                "parent": key.rpartition(".")[0] or None,
                "source": source_ids[fid],
                "state": "collapsed" if key in collapsed else node["state"],
            }
        )
        if key not in collapsed:
            pending.extend(reversed(node["children"]))
    if len(steps) > DEFAULT_MAX_NODES or sum(s["end"] - s["start"] + 1 for s in sources) > MAX_CONTEXT_LINES:
        raise _too_large()

    pid = workspace.project["id"]
    index = store.file_index(pid)
    declarations = set()
    size = 0
    for name, functions in by_file.items():
        text = _verified_text(workspace, name, index)
        lang = functions[0].language
        python = lang == "python"
        java = lang == "java"
        extracted = {} if (python or java) else _c_sources(text, functions)
        for function in functions:
            source_id = source_ids[function.id]
            source = sources[source_id]
            if python:
                lines = _python_source(text, function, graph.files[name]["functions"])
            elif java:
                lines = text.split("\n")[source["start"] - 1 : source["end"]]
            else:
                lines = extracted.get(function.id)
            if not lines or len(lines) != source["end"] - source["start"] + 1:
                raise CodeLensError("函数范围与源码不一致，请重新分析项目。", 409)
            source["lines"] = lines
            size += sum(map(len, lines))
            if size > MAX_CONTEXT_BYTES:
                raise _too_large(size)
            for var in _globals(graph, function, lines):
                declarations.add(var["file"])
                variables.append(
                    {
                        "source": source_id,
                        **{k: var[k] for k in ("name", "type", "volatile", "const", "read", "write")},
                    }
                )
    for name in declarations.difference(by_file):
        _verified_text(workspace, name, index)
    context = {
        "steps": steps,
        "sources": sources,
        "globals": variables,
        "interrupt": tree["interrupt"],
        "registers": _registers(load_device(store, pid), sources),
    }
    actual = _compact_size(context)
    if actual > MAX_CONTEXT_BYTES and context["registers"]:
        for reg in context["registers"]:
            for field in reg["fields"]:
                field["enums"] = []
        actual = _compact_size(context)
    if actual > MAX_CONTEXT_BYTES:
        raise _too_large(actual)
    return context
