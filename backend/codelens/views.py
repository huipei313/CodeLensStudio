"""Plain-data views of a workspace for the API layer."""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import quote

from .errors import CodeLensError
from .graph import ISR_KINDS, KIND_LABEL, Function, ProjectGraph, Variable
from .noise import CATEGORIES, DEFAULT_RULES
from .scanner import read_text
from .workspace import Workspace

THREAD_KINDS = {"main", "task", "timer"}
_INIT_FUNC = re.compile(
    r"^(?:MX_|SystemClock_Config|Error_Handler|MPU_Config|HAL_\w*Msp(?:De)?Init|__init__$)"
    r"|(?:_Init|_DeInit|_Config|_Setup|_Reset)$",
    re.IGNORECASE,
)
_ROLE_ORDER = {"core": 0, "helper": 1, "init": 2}


def attachment(project: dict, suffix: str) -> dict[str, str]:
    """Headers that make the browser save a response under the name of the project."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", project["name"]).strip(" .") or "project"
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{name}-{suffix}', safe='')}"}


def _function_ref(function: Function) -> dict:
    return {
        "id": function.id,
        "name": function.name,
        "qualname": function.qualname,
        "file": function.file,
        "start": function.facts["start"],
        "end": function.facts["end"],
        "noise": function.noise.category if function.noise else None,
    }


def get_function(graph: ProjectGraph, function_id: str) -> Function:
    if function_id not in graph.functions:
        raise CodeLensError("函数不存在，代码可能已变化，请重新分析项目。", 404)
    return graph.functions[function_id]


def overview(workspace: Workspace) -> dict:
    graph = workspace.graph
    languages = Counter(facts["language"] for facts in graph.files.values())
    noise = Counter(rule.category for rule in graph.file_noise.values() if rule)
    return {
        "project": {k: v for k, v in workspace.project.items() if k != "settings"},
        "stats": {
            "files": len(graph.files),
            "lines": sum(facts["lines"] for facts in graph.files.values()),
            "user_files": sum(rule is None for rule in graph.file_noise.values()),
            "user_functions": sum(f.noise is None for f in graph.functions.values()),
            "functions": len(graph.functions),
            "languages": dict(languages),
            "noise_files": dict(noise),
            "syntax_warnings": sorted(
                p for p, facts in graph.files.items() if facts["has_errors"] and graph.file_noise[p] is None
            ),
            "skipped": workspace.scan.skipped,
            "parsed": workspace.parsed,
        },
        "noise": noise_settings(workspace),
        "entries": entries(graph),
        "modules": _cached_modules(workspace),
        "audit": workspace.audit()["counts"],
    }


def noise_settings(workspace: Workspace) -> dict:
    return {
        "settings": workspace.settings,
        "categories": CATEGORIES,
        "rules": [rule.as_dict() for rule in DEFAULT_RULES],
    }


def entries(graph: ProjectGraph) -> list[dict]:
    return [
        {
            **_function_ref(graph.functions[entry.function_id]),
            "kind": entry.kind,
            "kind_label": KIND_LABEL[entry.kind],
            "detail": entry.detail,
            "inferred": entry.inferred,
            "reach": entry.reach,
            "registered_at": entry.registered_at,
            "triggered_by": entry.triggered_by,
        }
        for entry in graph.entries
    ]


def _cached_modules(workspace: Workspace) -> list[dict]:
    with workspace._lock:
        if workspace._modules is None:
            workspace._modules = modules(workspace.graph)
        return workspace._modules


def _reach_counts(graph: ProjectGraph, interrupt: bool) -> dict[str, int]:
    """Compute reachable non-noise user function counts for every node in O(V+E) via SCC + bitset DP."""
    nodes = list(graph.functions)
    idx = {fid: i for i, fid in enumerate(nodes)}
    n = len(nodes)
    user_bit = [1 << i if graph.functions[fid].noise is None else 0 for i, fid in enumerate(nodes)]
    adj: list[list[int]] = [[] for _ in range(n)]
    for i, fid in enumerate(nodes):
        fn = graph.functions[fid]
        seen_t: set[int] = set()
        for edge in fn.edges:
            if edge.call.get("dead") or not graph.follows(fn, edge, interrupt):
                continue
            for target in edge.targets:
                ti = idx.get(target)
                if ti is not None and ti != i and ti not in seen_t:
                    seen_t.add(ti)
                    adj[i].append(ti)

    # Iterative Tarjan's SCC algorithm (post-order yields reverse topological order of SCCs).
    disc = [-1] * n
    low = [0] * n
    on_stack = [False] * n
    tarjan_stack: list[int] = []
    comp = [-1] * n
    sccs: list[list[int]] = []
    timer = 0
    for start in range(n):
        if disc[start] != -1:
            continue
        call_stack: list[tuple[int, int]] = [(start, 0)]
        disc[start] = low[start] = timer
        timer += 1
        tarjan_stack.append(start)
        on_stack[start] = True
        while call_stack:
            u, ei = call_stack[-1]
            if ei < len(adj[u]):
                call_stack[-1] = (u, ei + 1)
                v = adj[u][ei]
                if disc[v] == -1:
                    disc[v] = low[v] = timer
                    timer += 1
                    tarjan_stack.append(v)
                    on_stack[v] = True
                    call_stack.append((v, 0))
                elif on_stack[v] and disc[v] < low[u]:
                    low[u] = disc[v]
            else:
                call_stack.pop()
                if low[u] == disc[u]:
                    cid = len(sccs)
                    members: list[int] = []
                    while True:
                        w = tarjan_stack.pop()
                        on_stack[w] = False
                        comp[w] = cid
                        members.append(w)
                        if w == u:
                            break
                    sccs.append(members)
                if call_stack:
                    p = call_stack[-1][0]
                    low[p] = min(low[p], low[u])

    # sccs is already in reverse topological order (callees before callers).
    comp_mask = [0] * len(sccs)
    for cid, members in enumerate(sccs):
        mask = 0
        for u in members:
            mask |= user_bit[u]
        for u in members:
            for v in adj[u]:
                cv = comp[v]
                if cv != cid:
                    mask |= comp_mask[cv]
        comp_mask[cid] = mask

    return {
        fid: (comp_mask[comp[i]] & ~user_bit[i]).bit_count()
        for i, fid in enumerate(nodes)
    }


def modules(graph: ProjectGraph) -> list[dict]:
    """Group non-entry user functions by source file so business logic is directly navigable."""
    entry_ids = {entry.function_id for entry in graph.entries}
    sides_by_fn: dict[str, set[str]] = {}
    for entry in graph.entries:
        if entry.noise is not None:
            continue
        side = (
            "isr"
            if entry.kind in ISR_KINDS
            else "thread"
            if entry.kind in THREAD_KINDS
            else "exception"
            if entry.kind == "exception"
            else ""
        )
        if not side:
            continue
        for fid in graph.reach(entry.function_id, entry.kind in ISR_KINDS):
            sides_by_fn.setdefault(fid, set()).add(side)

    reach_thread = _reach_counts(graph, False)
    reach_isr = _reach_counts(graph, True)

    grouped: dict[str, list[dict]] = {}
    for function in graph.functions.values():
        if function.noise is not None or function.id in entry_ids:
            continue
        lines = max(1, function.facts["end"] - function.facts["start"] + 1)
        sides = sorted(sides_by_fn.get(function.id, ()))
        reach = reach_isr[function.id] if ("isr" in sides and "thread" not in sides) else reach_thread[function.id]
        callers = len(
            {
                caller_id
                for caller_id, edge in function.callers
                if not edge.call.get("dead") and graph.functions[caller_id].noise is None
            }
        )
        if _INIT_FUNC.search(function.name):
            role = "init"
        elif lines >= 8 or reach >= 1 or callers >= 1 and sides:
            role = "core"
        else:
            role = "helper"
        doc = function.facts.get("doc", "").split("\n")[0].strip()[:100]
        grouped.setdefault(function.file, []).append(
            {
                **_function_ref(function),
                "lines": lines,
                "reach": reach,
                "role": role,
                "sides": sides,
                "callers": callers,
                "doc": doc,
            }
        )
    result = []
    for path, functions in grouped.items():
        functions.sort(key=lambda item: (_ROLE_ORDER[item["role"]], -item["reach"], -item["lines"], item["start"]))
        core_count = sum(item["role"] == "core" for item in functions)
        core_lines = sum(item["lines"] for item in functions if item["role"] == "core")
        result.append(
            {
                "file": path,
                "core_count": core_count,
                "total_count": len(functions),
                "core_lines": core_lines,
                "functions": functions,
            }
        )
    result.sort(key=lambda item: (-item["core_count"], -item["core_lines"], item["file"].lower()))
    return result


def tree(workspace: Workspace) -> dict:
    with workspace._lock:
        if workspace._tree is not None:
            return workspace._tree
    graph = workspace.graph
    root: dict = {"name": workspace.project["name"], "path": "", "dirs": {}, "files": []}
    for path in sorted(graph.files, key=str.lower):
        node = root
        *folders, name = path.split("/")
        for folder in folders:
            prefix = f"{node['path']}/{folder}" if node["path"] else folder
            node = node["dirs"].setdefault(folder, {"name": folder, "path": prefix, "dirs": {}, "files": []})
        rule = graph.file_noise[path]
        node["files"].append(
            {
                "name": name,
                "path": path,
                "language": graph.files[path]["language"],
                "lines": graph.files[path]["lines"],
                "functions": len(graph.functions_by_file.get(path, ())),
                "noise": rule.category if rule else None,
                "rule": rule.pattern if rule else None,
            }
        )

    def finish(node: dict) -> dict:
        dirs = [finish(child) for child in node["dirs"].values()]
        categories = {f["noise"] for f in node["files"]} | {d["noise"] for d in dirs}
        # A directory gets a category only when everything inside it belongs to that one category.
        noise = categories.pop() if len(categories) == 1 else None
        return {**node, "dirs": dirs, "noise": noise}

    built = finish(root)
    with workspace._lock:
        workspace._tree = built
    return built


def file_view(workspace: Workspace, path: str) -> dict:
    graph = workspace.graph
    # Only scanned files are readable, so a request can never escape the project directory.
    if path not in graph.files:
        raise CodeLensError("文件不在项目的源文件列表中。", 404)
    try:
        stat = (workspace.root / path).stat()
        text = read_text(workspace.root, path)
    except OSError as error:
        raise CodeLensError(f"文件无法读取，可能已被移动或删除：{path}", 410) from error
    facts = graph.files[path]
    return {
        "path": path,
        "language": facts["language"],
        "text": text,
        "stale": (stat.st_size, stat.st_mtime_ns) != workspace.stamps[path],
        "noise": graph.file_noise[path].category if graph.file_noise[path] else None,
        "functions": [
            _function_ref(f) for f in sorted(graph.functions_by_file.get(path, ()), key=lambda f: f.facts["start"])
        ],
        "types": [
            {"name": t["name"], "kind": t["kind"], "line": t["line"], "end": t["end"]} for t in facts["types"] if t["name"]
        ],
        "globals": [
            {"name": g["name"], "type": g["type"], "line": g["line"], "volatile": g["volatile"], "extern": g["extern"]}
            for g in facts["globals"]
        ],
        "includes": graph.includes[path],
        "included_by": sorted(graph.included_by.get(path, ())),
    }


def includes_graph(workspace: Workspace) -> dict:
    """File-level include and import graph restricted to files that are not hidden."""
    graph = workspace.graph
    hidden = workspace.hidden
    shown = {p for p, rule in graph.file_noise.items() if rule is None or rule.category not in hidden}
    edges = [
        {"from": path, "to": item["file"], "line": item["line"]}
        for path in sorted(shown)
        for item in graph.includes[path]
        if item["file"] in shown
    ]
    unresolved = Counter(
        item["target"] for path in shown for item in graph.includes[path] if item["file"] is None
    )
    return {"nodes": sorted(shown), "edges": edges, "external": dict(unresolved.most_common())}


def _side(contexts: list[dict]) -> list[str]:
    sides = set()
    for context in contexts:
        if context["kind"] in ISR_KINDS:
            sides.add("isr")
        elif context["kind"] in THREAD_KINDS:
            sides.add("thread")
        elif context["kind"] == "exception":
            sides.add("exception")
    return sorted(sides)


def function_view(workspace: Workspace, function_id: str) -> dict:
    graph = workspace.graph
    function = get_function(graph, function_id)
    facts = function.facts

    callers: dict[str, dict] = {}
    for caller_id, edge in function.callers:
        if edge.call.get("dead"):
            continue
        item = callers.setdefault(
            caller_id, {**_function_ref(graph.functions[caller_id]), "lines": [], "inferred": True, "link": edge.link}
        )
        item["lines"] = sorted({*item["lines"], edge.call["line"]})
        if not edge.inferred:
            item["inferred"], item["link"] = False, edge.link

    callees: dict[str, dict] = {}
    for edge in function.edges:
        for target in edge.targets or [None]:
            key = target or edge.callee
            if key not in callees:
                known = graph.functions.get(target) if target else None
                reference = (
                    _function_ref(known)
                    if known
                    else {
                        "id": None, "name": edge.callee, "qualname": edge.callee, "file": None, "start": 0, "end": 0,
                        "noise": edge.noise.category if edge.noise else None,
                    }
                )
                callees[key] = {
                    **reference, "lines": [], "inferred": edge.inferred, "link": edge.link,
                    "via_macro": edge.via_macro, "dead": True,
                }  # fmt: skip
            item = callees[key]
            item["lines"] = sorted({*item["lines"], edge.call["line"]})
            item["inferred"] = item["inferred"] and edge.inferred
            item["dead"] = item["dead"] and bool(edge.call.get("dead"))

    contexts = graph.contexts(function_id)
    entry = graph.entry_for(function_id)
    return {
        **_function_ref(function),
        "language": function.language,
        "signature": facts["signature"],
        "doc": facts["doc"],
        "params": facts["params"],
        "static": facts["static"],
        "weak": facts["weak"],
        "entry": {"kind": entry.kind, "label": KIND_LABEL[entry.kind], "detail": entry.detail} if entry else None,
        "contexts": contexts,
        "sides": _side(contexts),
        "callers": sorted(callers.values(), key=lambda c: (c["noise"] is not None, c["file"], c["start"])),
        "callees": list(callees.values()),
        "variables": function_variables(graph, function),
        "findings": _findings_for(workspace, function_id),
    }


def function_variables(graph: ProjectGraph, function: Function, *, include_sides: bool = True) -> list[dict]:
    used: dict[tuple[str, str], dict] = {}
    names = {access["name"] for access in function.facts["accesses"]}
    for name in names:
        for variable in graph.variables_by_name.get(name.rpartition("::")[2], ()):
            for owner, access in variable.accesses:
                if owner != function.id:
                    continue
                path = access.get("path", "")
                item = used.setdefault((variable.id, path), {"variable": variable, "path": path, "read": [], "write": []})
                if access["rw"] in ("r", "rw", "addr"):
                    item["read"].append(access["line"])
                if "w" in access["rw"]:
                    item["write"].append(access["line"])
    result = []
    for item in used.values():
        variable: Variable = item["variable"]
        info = graph.field_info(variable, item["path"])
        result.append(
            {
                "id": variable.id,
                "name": variable.facts["name"] + (f".{item['path']}" if item["path"] else ""),
                "type": info["type"],
                "volatile": info["volatile"],
                "const": variable.facts["const"],
                "file": variable.file,
                "line": variable.facts["line"],
                "read": sorted(set(item["read"])),
                "write": sorted(set(item["write"])),
                "sides": _variable_sides(graph, variable, item["path"]) if include_sides else {},
            }
        )
    return sorted(result, key=lambda v: (min(v["read"] + v["write"]), v["name"]))


def _variable_sides(graph: ProjectGraph, variable: Variable, path: str) -> dict:
    """Which execution contexts read and write a variable (or one of its fields) anywhere in the project."""
    sides: dict[str, set[str]] = {"read": set(), "write": set()}
    for owner, access in variable.accesses:
        other = access.get("path", "")
        if access.get("dead") or (path and other and other != path):
            continue
        found = _side(graph.contexts(owner))
        if access["rw"] in ("r", "rw", "addr"):
            sides["read"].update(found)
        if "w" in access["rw"]:
            sides["write"].update(found)
    return {mode: sorted(found) for mode, found in sides.items()}


def variable_view(workspace: Workspace, variable_id: str) -> dict:
    graph = workspace.graph
    variable = graph.variables.get(variable_id)
    if variable is None:
        raise CodeLensError("变量不存在，代码可能已变化，请重新分析项目。", 404)
    accesses = [
        {
            "function": owner,
            "name": graph.functions[owner].name,
            "file": graph.functions[owner].file,
            "line": access["line"],
            "rw": access["rw"],
            "path": access.get("path", ""),
            "critical": bool(access.get("critical")),
            "sides": _side(graph.contexts(owner)),
        }
        for owner, access in variable.accesses
    ]
    return {
        "id": variable.id,
        "name": variable.facts["name"],
        "type": variable.facts["type"],
        "volatile": variable.facts["volatile"],
        "file": variable.file,
        "line": variable.facts["line"],
        "accesses": sorted(accesses, key=lambda a: (a["file"], a["line"])),
    }


def _findings_for(workspace: Workspace, function_id: str) -> list[str]:
    found = []
    for finding in workspace.audit()["findings"]:
        involved = {finding.get("function")}
        involved.update(a["function"] for key in ("isr_accesses", "thread_accesses") for a in finding.get(key, ()))
        if function_id in involved:
            found.append(finding["id"])
    return found


def search(workspace: Workspace, query: str, limit: int = 60) -> list[dict]:
    needle = query.strip().lower()
    if not needle:
        return []
    graph, hidden = workspace.graph, workspace.hidden
    found: list[tuple[tuple, dict]] = []

    def consider(name: str, kind: str, path: str, line: int, noise: str | None, function: str | None = None) -> None:
        text = name.lower()
        position = text.find(needle)
        if position < 0 or noise in hidden:
            return
        rank = 0 if text == needle else 1 if position == 0 else 2 if text[position - 1] in "_:." else 3
        item = {"name": name, "kind": kind, "file": path, "line": line, "noise": noise, "function": function}
        found.append(((noise is not None, rank, len(name), name, path), item))

    for function in graph.functions.values():
        noise = function.noise.category if function.noise else None
        consider(function.qualname, "function", function.file, function.facts["start"], noise, function.id)
    for path, facts in graph.files.items():
        rule = graph.file_noise[path]
        noise = rule.category if rule else None
        if noise in hidden:
            continue
        for record in facts["types"]:
            if record["name"]:
                consider(record["name"], record["kind"], path, record["line"], noise)
        for record in facts["macros"]:
            consider(record["name"], "macro", path, record["line"], noise)
        for record in facts["globals"]:
            if not record["extern"]:
                consider(record["name"], "variable", path, record["line"], noise)
        consider(path.rpartition("/")[2], "file", path, 1, noise)
    found.sort(key=lambda pair: pair[0])
    return [item for _, item in found[:limit]]
