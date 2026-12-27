"""Execution slices: an ordered, noise-filtered walk of the call tree from one entry point."""

from __future__ import annotations

from .graph import ISR_KINDS, Edge, Function, Handle, ProjectGraph

DEFAULT_DEPTH = 6
DEFAULT_MAX_NODES = 400
# Levels opened below a node the user expands beyond the depth limit.
EXPAND_DEPTH = 2
# Library code calling back into user code is part of the execution path even when the library is hidden.
_INVERTING_CATEGORIES = {"vendor", "middleware", "library"}


class Slicer:
    def __init__(
        self,
        graph: ProjectGraph,
        hidden_categories: set[str],
        interrupt: bool,
        max_nodes: int,
        expand: frozenset[str] = frozenset(),
    ):
        self.graph = graph
        self.hidden = hidden_categories
        self.interrupt = interrupt
        self.max_nodes = max_nodes
        self.requested = expand
        self.count = 0
        self.expanded: dict[str, str] = {}
        self._surfaced: dict[tuple[str, Handle | None], list[tuple[str, list[str], bool, Handle | None]]] = {}

    def build(self, function_id: str, max_depth: int) -> dict:
        root = self._node(self.graph.functions[function_id], "0", 0)
        self._expand(root, max_depth, [function_id], None)
        steps = []

        def flatten(node: dict) -> None:
            if not node["external"]:
                steps.append(node["key"])
            for child in node["children"]:
                flatten(child)

        flatten(root)
        return {
            "root": root,
            "steps": steps,
            "interrupt": self.interrupt,
            "max_depth": max_depth,
            "truncated": self.count >= self.max_nodes,
        }

    def _is_hidden(self, rule) -> bool:
        return rule is not None and rule.category in self.hidden

    def _node(self, function: Function, key: str, depth: int) -> dict:
        self.count += 1
        facts = function.facts
        return {
            "key": key,
            "function": function.id,
            "name": facts["name"],
            "qualname": facts["qualname"],
            "file": function.file,
            "start": facts["start"],
            "end": facts["end"],
            "signature": facts["signature"],
            "doc": facts["doc"].split("\n")[0][:160] if facts["doc"] else "",
            "depth": depth,
            "noise": function.noise.category if function.noise else None,
            "external": False,
            "link": "entry",
            "inferred": False,
            "via": [],
            "call_lines": [],
            "call_ends": [],
            "guards": [],
            "critical": False,
            "state": "leaf",
            "hidden_calls": [],
            "dead_calls": 0,
            "excluded": [],
            "children": [],
        }

    def _external(self, edge: Edge, key: str, depth: int) -> dict:
        self.count += 1
        return {
            "key": key,
            "function": None,
            "name": edge.callee,
            "qualname": edge.callee,
            "file": None,
            "start": 0,
            "end": 0,
            "signature": "",
            "doc": "",
            "depth": depth,
            "noise": edge.noise.category if edge.noise else None,
            "external": True,
            "link": edge.link,
            "inferred": False,
            "via": [edge.via_macro] if edge.via_macro else [],
            "call_lines": [],
            "call_ends": [],
            "guards": [],
            "critical": False,
            "state": "leaf",
            "hidden_calls": [],
            "dead_calls": 0,
            "excluded": [],
            "children": [],
        }

    def _expand(self, node: dict, remaining: int, stack: list[str], handle: Handle | None) -> None:
        function = self.graph.functions[node["function"]]
        planned = self._plan(function, node, handle)
        if not planned:
            return
        if node["key"] in self.requested:
            remaining = max(remaining, EXPAND_DEPTH)
        if remaining <= 0 or self.count >= self.max_nodes:
            node["state"] = "truncated"
            return
        node["state"] = "open"
        self.expanded[function.id] = node["key"]
        handles: dict[str, Handle | None] = {}
        for index, (edge, target, via, inferred, next_handle) in enumerate(planned):
            key = f"{node['key']}.{index}"
            previous = node["children"][-1] if node["children"] else None
            guards = edge.call.get("guards", [])
            identity = target if target is not None else edge.callee
            if (
                previous is not None
                and (previous["function"] or previous["name"]) == identity
                and previous["guards"] == guards
                and previous["via"] == via
            ):
                if edge.call["line"] not in previous["call_lines"]:
                    previous["call_lines"].append(edge.call["line"])
                    previous["call_ends"].append(edge.call["end"])
                continue
            if target is None:
                child = self._external(edge, key, node["depth"] + 1)
            else:
                child = self._node(self.graph.functions[target], key, node["depth"] + 1)
                child["link"] = edge.link
                child["inferred"] = inferred
                child["via"] = via
            child["guards"] = guards
            child["critical"] = bool(edge.call.get("critical"))
            child["call_lines"] = [edge.call["line"]]
            child["call_ends"] = [edge.call["end"]]
            node["children"].append(child)
            handles[key] = next_handle
        for child in node["children"]:
            target = child["function"]
            if target is None:
                continue
            if target in stack:
                child["state"] = "recursive"
            elif target in self.expanded and child["key"] not in self.requested:
                child["state"] = "repeat"
                child["repeat_of"] = self.expanded[target]
            else:
                self._expand(child, remaining - 1, [*stack, target], handles[child["key"]])

    def _plan(
        self, function: Function, node: dict, handle: Handle | None
    ) -> list[tuple[Edge, str | None, list[str], bool, Handle | None]]:
        """Visible calls in source order; hidden ones are summarised on the node."""
        planned: list[tuple[Edge, str | None, list[str], bool, Handle | None]] = []
        hidden: dict[str, None] = {}
        for edge in function.edges:
            if edge.call.get("dead"):
                node["dead_calls"] += 1
                continue
            if not self.graph.follows(function, edge, self.interrupt):
                continue
            if excluded := self.graph.excluded_guard(function, edge, handle):
                if excluded not in node["excluded"]:
                    node["excluded"].append(excluded)
                continue
            macro = [edge.via_macro] if edge.via_macro else []
            if not edge.targets:
                if edge.link == "macro" or self._is_hidden(edge.noise):
                    hidden[edge.callee] = None
                else:
                    planned.append((edge, None, macro, False, None))
                continue
            for target, next_handle in self.graph.successors(function, edge, handle):
                if not self._is_hidden(self.graph.functions[target].noise):
                    via = [edge.callee] if edge.link == "bridge" else macro
                    planned.append((edge, target, via, edge.inferred, next_handle))
                    continue
                hidden[self.graph.functions[target].name] = None
                for surfaced, via, inferred, inner in self._surface(target, next_handle):
                    planned.append((edge, surfaced, macro + via, inferred or edge.inferred, inner))
        node["hidden_calls"] = list(hidden)
        return planned

    def _surface(self, function_id: str, handle: Handle | None) -> list[tuple[str, list[str], bool, Handle | None]]:
        """User functions that a hidden library function calls back into."""
        key = (function_id, handle)
        if key in self._surfaced:
            return self._surfaced[key]
        found: dict[str, tuple[list[str], bool, Handle | None]] = {}
        seen = {key}

        def walk(fid: str, handle: Handle | None, via: list[str], inferred: bool) -> None:
            function = self.graph.functions[fid]
            library = function.noise is not None and function.noise.category in _INVERTING_CATEGORIES
            via = [*via, function.name]
            for edge in function.edges:
                if edge.call.get("dead") or not self.graph.follows(function, edge, self.interrupt):
                    continue
                if self.graph.excluded_guard(function, edge, handle):
                    continue
                guess = inferred or edge.inferred
                for target, next_handle in self.graph.successors(function, edge, handle):
                    if not self._is_hidden(self.graph.functions[target].noise):
                        if library and (target not in found or (found[target][1] and not guess)):
                            found[target] = (via, guess, next_handle)
                    elif (target, next_handle) not in seen and len(via) < 12:
                        seen.add((target, next_handle))
                        walk(target, next_handle, via, guess)

        walk(function_id, handle, [], False)
        self._surfaced[key] = [(target, *rest) for target, rest in found.items()]
        return self._surfaced[key]


def build_slice(
    graph: ProjectGraph,
    function_id: str,
    hidden_categories: set[str],
    max_depth: int = DEFAULT_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    interrupt: bool | None = None,
    expand: frozenset[str] = frozenset(),
) -> dict:
    if interrupt is None:
        entry = graph.entry_for(function_id)
        if entry is not None:
            interrupt = entry.kind in ISR_KINDS
        else:
            interrupt = any(c["kind"] in ISR_KINDS for c in graph.contexts(function_id))
    return Slicer(graph, hidden_categories, interrupt, max_nodes, expand).build(function_id, max_depth)
