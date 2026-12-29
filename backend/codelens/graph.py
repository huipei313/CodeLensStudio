"""Cross-file symbol resolution, call graph, entry points and execution contexts."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from posixpath import basename, dirname, join, normpath

from .noise import NoiseClassifier, Rule

FAULT_HANDLERS = {
    "NMI_Handler", "HardFault_Handler", "MemManage_Handler", "BusFault_Handler", "UsageFault_Handler",
    "SecureFault_Handler", "DebugMon_Handler",
}  # fmt: skip
SYSTEM_HANDLERS = {"SysTick_Handler", "PendSV_Handler", "SVC_Handler"}
MAIN_NAMES = {"main", "app_main", "wmain", "WinMain", "$Sub$$main"}
ARDUINO_NAMES = {"setup", "loop"}

_ISR_NAME = re.compile(r"\w+_IRQHandler$")
_ISR_CONVENTION = re.compile(r"(?:_isr|_ISR|Isr|ISR)$")
_HAL_DISPATCH = re.compile(r"^HAL_(\w+?)_IRQHandler$")
_HAL_CALLBACK = re.compile(r"^HAL_\w+Callback$")
_HANDLE_LINK = re.compile(r"^_*HAL_LINK\w+$")
_HANDLE_TYPE = re.compile(r"\b(\w+?)_HandleTypeDef\b")
_INSTANCE_TEST = re.compile(r"^\(*\s*(\w+)\s*->\s*Instance\s*==\s*(\w+)\s*\)*$")
_HANDLE_TEST = re.compile(r"^\(*\s*(\w+)\s*==\s*&\s*(\w+)\s*\)*$")


@dataclass(frozen=True, slots=True)
class Registration:
    pattern: re.Pattern[str]
    argument: int | str  # positional index, or keyword name for Python
    kind: str


def _reg(pattern: str, argument: int | str, kind: str) -> Registration:
    return Registration(re.compile(pattern), argument, kind)


# API conventions that hand a function over to a scheduler or an interrupt controller.
REGISTRATIONS = [
    _reg(r"^xTaskCreate(?:Static|Restricted|PinnedToCore|StaticPinnedToCore|AffinitySet)?$", 0, "task"),
    _reg(r"^osThreadNew$", 0, "task"),
    _reg(r"^osThreadDef$", 1, "task"),
    _reg(r"^osThreadStaticDef$", 1, "task"),
    _reg(r"^tx_thread_create$", 2, "task"),
    _reg(r"^rt_thread_create$", 1, "task"),
    _reg(r"^rt_thread_init$", 2, "task"),
    _reg(r"^K_THREAD_DEFINE$", 2, "task"),
    _reg(r"^k_thread_create$", 3, "task"),
    _reg(r"^pthread_create$", 2, "task"),
    _reg(r"^xTimerCreate(?:Static)?$", 4, "timer"),
    _reg(r"^osTimerNew$", 0, "timer"),
    _reg(r"^HAL_\w+_RegisterCallback$", 2, "callback"),
    _reg(r"^HAL_\w+_Register\w*Callback$", 1, "callback"),
    _reg(r"^attachInterrupt$", 1, "isr"),
    _reg(r"^(?:__)?NVIC_SetVector$", 1, "isr"),
    _reg(r"^irq_set_(?:exclusive|shared)_handler$|^irq_add_shared_handler$", 1, "isr"),
    _reg(r"^gpio_isr_handler_add$", 1, "isr"),
    _reg(r"^gpio_set_irq_enabled_with_callback$", 3, "isr"),
    _reg(r"^esp_intr_alloc$", 2, "isr"),
    _reg(r"^request_irq$", 1, "isr"),
    _reg(r"^IRQ_CONNECT$", 2, "isr"),
    _reg(r"^Interrupt_register$", 1, "isr"),
    _reg(r"^(?:Thread|Process)$", "target", "task"),
    _reg(r"^irq$", "handler", "isr"),
    _reg(r"^signal$", 1, "callback"),
]
_ROUTE_DECORATOR = re.compile(
    r"\.(?:route|get|post|put|delete|patch|websocket)\("
    r"|^(?:Get|Post|Put|Delete|Patch|Request)Mapping\b|^(?:GET|POST|PUT|DELETE|PATCH|Path)\b"
)
_COMMAND_DECORATOR = re.compile(r"\b(?:click|typer)\b.*command|\.(?:command|task)\b")
_JAVA_TIMER_DECORATOR = re.compile(r"^Scheduled\b")
_JAVA_LISTENER_DECORATOR = re.compile(r"^(?:Event|Kafka|Rabbit|Jms)Listener\b")

KIND_LABEL = {
    "main": "主程序",
    "isr": "中断服务",
    "exception": "故障异常",
    "callback": "回调",
    "task": "任务",
    "timer": "软件定时器",
    "command": "命令与路由",
}
ISR_KINDS = {"isr", "callback"}


@dataclass(frozen=True, slots=True)
class Handle:
    """A driver handle variable, e.g. ``TIM_HandleTypeDef htim3`` with ``htim3.Instance = TIM3``."""

    name: str
    family: str
    owner: str
    instance: str | None


@dataclass(slots=True)
class Edge:
    callee: str
    call: dict
    targets: list[str]
    link: str  # direct | override | macro | indirect | bridge | ambiguous | external
    via_macro: str | None = None
    noise: Rule | None = None
    # Peripheral prefixes seen among every candidate of a function-pointer call.
    families: frozenset[str] = frozenset()

    @property
    def inferred(self) -> bool:
        return self.link in ("indirect", "bridge", "ambiguous")


@dataclass(slots=True)
class Function:
    id: str
    file: str
    language: str
    facts: dict
    noise: Rule | None
    edges: list[Edge] = field(default_factory=list)
    callers: list[tuple[str, Edge]] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.facts["name"]

    @property
    def qualname(self) -> str:
        return self.facts["qualname"]


@dataclass(slots=True)
class Variable:
    id: str
    file: str
    facts: dict
    noise: Rule | None
    accesses: list[tuple[str, dict]] = field(default_factory=list)


@dataclass(slots=True)
class Entry:
    function_id: str
    kind: str
    detail: str
    inferred: bool
    noise: Rule | None
    registered_at: dict | None = None
    reach: int = 0
    triggered_by: list[dict] = field(default_factory=list)


@dataclass(slots=True)
class Reach:
    """How a function is reached from one entry."""

    phases: set[str] = field(default_factory=set)
    unprotected: set[str] = field(default_factory=set)
    inferred: bool = True  # False once some path uses only direct calls


class ProjectGraph:
    def __init__(self, facts_by_file: dict[str, dict], classifier: NoiseClassifier):
        self.files = facts_by_file
        self.classifier = classifier
        self.file_noise = {path: classifier.file(path) for path in facts_by_file}
        self.functions: dict[str, Function] = {}
        self.functions_by_file: dict[str, list[Function]] = defaultdict(list)
        self.by_name: dict[str, list[Function]] = defaultdict(list)
        self.by_qualname: dict[str, list[Function]] = defaultdict(list)
        self.macros: dict[str, list[tuple[str, dict]]] = defaultdict(list)
        self.types: dict[str, list[tuple[str, dict]]] = defaultdict(list)
        self.variables: dict[str, Variable] = {}
        self.variables_by_name: dict[str, list[Variable]] = defaultdict(list)
        # Function pointer name -> (assigned function name, function performing the assignment)
        self.assigned: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
        self.handles: dict[str, Handle] = {}
        self.vectors: set[str] = set()
        self.includes: dict[str, list[dict]] = {}
        self.included_by: dict[str, set[str]] = defaultdict(set)
        self.imports: dict[str, dict[str, tuple[str, str]]] = {}
        self._java_classes: dict[str, str] = {}
        self._java_packages: dict[str, list[str]] = defaultdict(list)
        self._basenames: dict[str, list[str]] = defaultdict(list)
        self._closure: dict[str, frozenset[str]] = {}
        self._reach_cache: dict[tuple[str, bool], dict[str, Reach]] = {}

        self._index()
        self._resolve_includes()
        self._resolve_calls()
        self._resolve_accesses()
        self.entries: list[Entry] = self._discover_entries()
        self._entry_by_function = {entry.function_id: entry for entry in self.entries}

    # ---- indexing ------------------------------------------------------------------------------

    def _index(self) -> None:
        for path, facts in self.files.items():
            self._basenames[basename(path).lower()].append(path)
            noise = self.file_noise[path]
            for record in facts["functions"]:
                fid = f"{path}::{record['qualname']}"
                if fid in self.functions:
                    fid = f"{fid}@{record['start']}"
                rule = noise or self.classifier.function(record["name"], external=False)
                function = Function(fid, path, facts["language"], record, rule)
                self.functions[fid] = function
                self.functions_by_file[path].append(function)
                self.by_name[record["name"]].append(function)
                self.by_qualname[record["qualname"]].append(function)
            for macro in facts["macros"]:
                self.macros[macro["name"]].append((path, macro))
            for record in facts["types"]:
                for name in (record["name"], *record.get("aliases", ())):
                    if name:
                        self.types[name].append((path, record))
                        if facts["language"] == "java":
                            pkg = facts.get("package", "")
                            fqn = f"{pkg}.{name}" if pkg else name
                            self._java_classes.setdefault(fqn, path)
            if facts["language"] == "java":
                self._java_packages[facts.get("package", "")].append(path)
            self.vectors.update(facts.get("vectors", ()))
        for path, facts in self.files.items():
            for record in facts["globals"]:
                if not record["extern"]:
                    self._add_variable(path, record)
        for path, facts in self.files.items():
            for record in facts["globals"]:
                if record["extern"] and record["name"] not in self.variables_by_name:
                    self._add_variable(path, record)

    def _add_variable(self, path: str, record: dict) -> None:
        vid = f"{path}::{record['name']}"
        if vid in self.variables:
            return
        variable = Variable(vid, path, record, self.file_noise[path])
        self.variables[vid] = variable
        self.variables_by_name[record["name"]].append(variable)
        short = record["name"].rpartition("::")[2]
        if short != record["name"]:
            self.variables_by_name[short].append(variable)

    # ---- includes and imports --------------------------------------------------------------------

    def _resolve_includes(self) -> None:
        for path, facts in self.files.items():
            resolved = []
            language = facts["language"]
            python = language == "python"
            java = language == "java"
            for item in facts["includes"]:
                if python:
                    target = self._resolve_module(path, item["target"])
                elif java:
                    target = self._resolve_java_import(item["target"])
                else:
                    target = self._resolve_header(path, item["target"])
                resolved.append({"target": item["target"], "line": item["line"], "file": target})
                if target:
                    self.included_by[target].add(path)
            self.includes[path] = resolved
            if python:
                self.imports[path] = self._import_names(path, facts["includes"])
            elif java:
                self.imports[path] = self._java_import_names(path, facts["package"], facts["includes"])

    def _resolve_java_import(self, target: str) -> str | None:
        if target.endswith(".*"):
            return None
        if path := self._java_classes.get(target):
            return path
        owner = target.rpartition(".")[0]
        return self._java_classes.get(owner)

    def _java_import_names(self, origin: str, package: str, includes: list[dict]) -> dict[str, tuple[str, str]]:
        names: dict[str, tuple[str, str]] = {}
        for same_pkg_path in self._java_packages.get(package, ()):
            if same_pkg_path == origin:
                continue
            for record in self.files[same_pkg_path]["types"]:
                names[record["name"]] = (same_pkg_path, record["name"])
        for item in includes:
            target = item["target"]
            if item.get("wildcard"):
                pkg = target.removesuffix(".*")
                for pkg_path in self._java_packages.get(pkg, ()):
                    for record in self.files[pkg_path]["types"]:
                        names[record["name"]] = (pkg_path, record["name"])
                continue
            if path := self._java_classes.get(target):
                short = target.rpartition(".")[2]
                names[short] = (path, short)
            elif item.get("static"):
                owner, _, member = target.rpartition(".")
                if path := self._java_classes.get(owner):
                    names[member] = (path, owner.rpartition(".")[2])
        return names

    def _nearest(self, origin: str, candidates: list[str]) -> str | None:
        if not candidates:
            return None
        return max(
            candidates, key=lambda c: (self.file_noise[c] is None, _common_depth(origin, c), -len(c))
        )

    def _resolve_header(self, origin: str, target: str) -> str | None:
        direct = normpath(join(dirname(origin), target))
        if direct in self.files:
            return direct
        suffix = target.replace("\\", "/").lstrip("./").lower()
        candidates = [
            p for p in self._basenames.get(basename(suffix), ()) if p.lower() == suffix or p.lower().endswith("/" + suffix)
        ]
        return self._nearest(origin, candidates)

    def _resolve_module(self, origin: str, module: str) -> str | None:
        level = len(module) - len(module.lstrip("."))
        parts = [p for p in module[level:].split(".") if p]
        if level:
            base = dirname(origin)
            for _ in range(level - 1):
                base = dirname(base)
            stem = "/".join([p for p in (base, *parts) if p])
            return next((c for c in (f"{stem}.py", f"{stem}/__init__.py", "__init__.py") if c in self.files), None)
        if not parts:
            return None
        stem = "/".join(parts).lower()
        found = [
            p
            for name, suffix in ((f"{parts[-1].lower()}.py", f"{stem}.py"), ("__init__.py", f"{stem}/__init__.py"))
            for p in self._basenames.get(name, ())
            if p.lower() == suffix or p.lower().endswith("/" + suffix)
        ]
        return self._nearest(origin, found)

    def _import_names(self, path: str, includes: list[dict]) -> dict[str, tuple[str, str]]:
        """Local name -> (file, symbol); an empty symbol means the name is a module."""
        names: dict[str, tuple[str, str]] = {}
        for item in includes:
            module = item["target"]
            target = self._resolve_module(path, module)
            for local, symbol in item.get("names", {}).items():
                if not item.get("from"):
                    if target:
                        names[local] = (target, "")
                    continue
                separator = "" if module.endswith(".") else "."
                submodule = self._resolve_module(path, f"{module}{separator}{symbol}") if symbol != "*" else None
                if target and (symbol == "*" or not submodule or self._defines(target, symbol)):
                    names[local if symbol != "*" else f"*{target}"] = (target, symbol)
                elif submodule:
                    names[local] = (submodule, "")
        return names

    def _defines(self, path: str, symbol: str) -> bool:
        facts = self.files[path]
        return any(f["qualname"] == symbol for f in facts["functions"]) or any(
            t["name"] == symbol for t in facts["types"]
        )

    def include_closure(self, path: str) -> frozenset[str]:
        if path not in self._closure:
            seen = {path}
            queue = deque([path])
            while queue:
                for item in self.includes.get(queue.popleft(), ()):
                    if item["file"] and item["file"] not in seen:
                        seen.add(item["file"])
                        queue.append(item["file"])
            self._closure[path] = frozenset(seen)
        return self._closure[path]

    # ---- call resolution -------------------------------------------------------------------------

    def _resolve_calls(self) -> None:
        for path, facts in self.files.items():
            for item in facts["fnptr_assigns"]:
                if item["target"] not in self.by_name:
                    continue
                owner = self.function_at(path, item["line"])
                assignment = (item["target"], owner.id if owner else None)
                if assignment not in self.assigned[item["field"]]:
                    self.assigned[item["field"]].append(assignment)
        self._pointer_edges: list[tuple[str, Edge, list[tuple[str, str | None]]]] = []
        for function in self.functions.values():
            for call in function.facts["calls"]:
                function.edges.extend(self._edges(function, call))
        self._drop_unassigned_targets()
        self._link_handles()
        for function in self.functions.values():
            for edge in function.edges:
                if not edge.targets:
                    edge.noise = self.classifier.function(edge.callee.rpartition("::")[2], external=True)
        for function in self.functions.values():
            for edge in function.edges:
                for target in edge.targets:
                    self.functions[target].callers.append((function.id, edge))

    def _edges(self, function: Function, call: dict) -> list[Edge]:
        if function.language == "python":
            edge = self._python_edge(function, call)
            return [edge] if edge else []
        if function.language == "java":
            edge = self._java_edge(function, call)
            return [edge] if edge else []
        return self._c_edges(function, call)

    def function_at(self, path: str, line: int) -> Function | None:
        inside = [f for f in self.functions_by_file.get(path, ()) if f.facts["start"] <= line <= f.facts["end"]]
        return max(inside, key=lambda f: f.facts["start"], default=None)

    def _drop_unassigned_targets(self) -> None:
        """Keep a function-pointer target only if the code that assigns it can run in this project.

        Driver libraries assign completion callbacks for every feature they support. An assignment inside a
        library function that nothing calls never happens, so its target is not a possible callee.
        """
        roots = [f.id for f in self.functions.values() if f.noise is None or f.name in self.vectors]
        if not any(f.noise is None for f in self.functions.values()):
            roots = list(self.functions)
        candidates: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
        for owner, _, found in self._pointer_edges:
            candidates[owner].extend(found)
        live: set[str] = set()
        waiting: dict[str, list[str]] = defaultdict(list)
        stack = roots
        while stack:
            fid = stack.pop()
            if fid in live:
                continue
            live.add(fid)
            stack.extend(waiting.pop(fid, ()))
            for edge in self.functions[fid].edges:
                if edge.link != "indirect":
                    stack.extend(edge.targets)
            for target, assigner in candidates.get(fid, ()):
                if assigner is None or assigner in live:
                    stack.append(target)
                else:
                    waiting[assigner].append(target)
        for _, edge, found in self._pointer_edges:
            kept = [target for target, assigner in found if assigner is None or assigner in live]
            edge.targets = list(dict.fromkeys(kept))
            if not edge.targets:
                edge.link = "external"

    def _link_handles(self) -> None:
        """Collect driver handles: peripheral family, instance, and the owner of shared (DMA) handles."""
        families: dict[str, set[str]] = defaultdict(set)
        instances: dict[str, set[str]] = defaultdict(set)
        owners: dict[str, set[str]] = defaultdict(set)
        for facts in self.files.values():
            for record in facts["globals"]:
                if match := _HANDLE_TYPE.search(record["type"]):
                    families[record["name"]].add(match.group(1))
        for facts in self.files.values():
            for item in facts["fnptr_assigns"]:
                if item["field"] == "Instance" and item.get("base") in families:
                    instances[item["base"]].add(self._alias(item["target"]))
        for function in self.functions.values():
            for call in function.facts["calls"]:
                arguments = call.get("args", ())
                if len(arguments) < 3 or not _HANDLE_LINK.match(call["name"]) or not arguments[2]:
                    continue
                if family := self._handle_param(function, arguments[0]) or _single(families.get(arguments[0])):
                    owners[arguments[2]].add(family)
        for name, found in families.items():
            if family := _single(found):
                owner = _single(owners.get(name)) or family
                self.handles[name] = Handle(name, family, owner, _single(instances.get(name)))

    def _alias(self, name: str) -> str:
        for _ in range(6):
            alias = next((m["alias"] for _, m in self.macros.get(name, ()) if m.get("alias")), None)
            if alias is None:
                break
            name = alias
        return name

    @staticmethod
    def _handle_param(function: Function, name: str) -> str | None:
        """Peripheral family of a parameter such as ``TIM_HandleTypeDef *htim``."""
        for param in function.facts["params"]:
            if param["name"] == name and (match := _HANDLE_TYPE.search(param["type"])):
                return match.group(1)
        return None

    def excluded_guard(self, function: Function, edge: Edge, handle: Handle | None) -> str | None:
        """The branch condition that cannot hold while the given handle is being serviced."""
        if handle is None:
            return None
        for kind, text, *_ in edge.call.get("guards", ()):
            if kind not in ("if", "else"):
                continue
            if match := _INSTANCE_TEST.match(text):
                if handle.instance is None:
                    continue
                equal = self._alias(match.group(2)) == handle.instance
            elif match := _HANDLE_TEST.match(text):
                if match.group(2) not in self.handles:
                    continue
                equal = match.group(2) == handle.name
            else:
                continue
            if self._handle_param(function, match.group(1)) == handle.family and equal != (kind == "if"):
                return text if kind == "if" else f"!({text})"
        return None

    def successors(self, function: Function, edge: Edge, handle: Handle | None) -> list[tuple[str, Handle | None]]:
        """Possible callees of an edge and the driver handle each of them works on."""
        targets = edge.targets
        if edge.link == "indirect" and handle is not None and handle.owner in edge.families:
            targets = [
                t
                for t in targets
                if self.functions[t].noise is None or self.functions[t].name.startswith(f"{handle.owner}_")
            ]
        arguments = edge.call.get("args", ())
        passed = next((self.handles[a] for a in arguments if a in self.handles), None)
        if passed is None and (
            function.noise is not None or any(self._handle_param(function, a) for a in arguments if a)
        ):
            passed = handle
        return [(t, passed) for t in targets]

    def _c_edges(self, function: Function, call: dict) -> list[Edge]:
        name, kind = call["name"], call["kind"]
        if kind == "member":
            target, inferred = self._method(function, call)
            if target:
                return [Edge(name, call, target, "ambiguous" if inferred else "direct")]
            return [self._indirect(function, call, name)]
        if kind == "indirect":
            return [self._indirect(function, call, name)]
        if kind == "new":
            constructor = self.by_qualname.get(f"{name}::{name.rpartition('::')[2]}", [])
            return [Edge(name, call, [constructor[0].id] if constructor else [], "direct" if constructor else "external")]
        target = self._function_target(function, name)
        if target is not None:
            weak_twin = any(c.facts["weak"] for c in self.by_name[name] if c is not target)
            override = weak_twin and not target.facts["weak"] and target.file != function.file
            return [Edge(name, call, [target.id], "override" if override else "direct")]
        if name in self.macros:
            return self._macro_edges(function, call, name)
        if name in self.assigned and name in self.variables_by_name:
            return [self._indirect(function, call, name)]
        if match := _HAL_DISPATCH.match(name):
            prefix = re.compile(rf"^HAL_{re.escape(match.group(1))}(?:Ex)?_\w*Callback$")
            bridged = [
                f.id
                for candidate, functions in self.by_name.items()
                if prefix.match(candidate)
                for f in functions
                if f.noise is None and not f.facts["weak"]
            ]
            if bridged:
                return [Edge(name, call, bridged, "bridge")]
        return [Edge(name, call, [], "external")]

    def _macro_edges(self, function: Function, call: dict, name: str) -> list[Edge]:
        edges: list[Edge] = []
        seen = {name}

        def expand(macro_name: str, depth: int) -> None:
            definitions = self.macros[macro_name]
            closure = self.include_closure(function.file)
            _, macro = next((d for d in definitions if d[0] in closure), definitions[0])
            for callee in macro.get("calls") or ([macro["alias"]] if macro.get("alias") else []):
                if callee in seen:
                    continue
                seen.add(callee)
                target = self._function_target(function, callee)
                if target is not None:
                    edges.append(Edge(callee, call, [target.id], "macro", via_macro=name))
                elif callee in self.macros and depth < 6:
                    expand(callee, depth + 1)
                elif macro.get("calls") or self.classifier.function(callee, external=True):
                    edges.append(Edge(callee, call, [], "macro", via_macro=name))

        expand(name, 0)
        return edges or [Edge(name, call, [], "macro", via_macro=name)]

    def _function_target(self, origin: Function, name: str) -> Function | None:
        candidates = self._scoped_candidates(origin, name)
        visible = []
        for candidate in candidates:
            if candidate.language == "python":
                continue
            if candidate.file == origin.file and candidate.facts["static"]:
                return candidate
            if candidate.facts["static"] and candidate.file not in self.include_closure(origin.file):
                continue
            visible.append(candidate)
        return max(visible, key=lambda c: self._rank(origin, c), default=None)

    def _scoped_candidates(self, origin: Function, name: str) -> list[Function]:
        scope = origin.facts["cls"]
        while scope:
            if found := self.by_qualname.get(f"{scope}::{name}"):
                return found
            scope = scope.rpartition("::")[0]
        if "::" in name:
            if found := self.by_qualname.get(name):
                return found
            suffix = "::" + name
            return [f for f in self.by_name.get(name.rpartition("::")[2], ()) if f.qualname.endswith(suffix)]
        return [f for f in self.by_name.get(name, ()) if not f.facts["cls"] or origin.language == "cpp"]

    def _rank(self, origin: Function, candidate: Function) -> tuple:
        in_test = candidate.noise is not None and candidate.noise.category == "test"
        origin_in_test = origin.noise is not None and origin.noise.category == "test"
        return (
            in_test == origin_in_test or not in_test,
            not candidate.facts["weak"],
            candidate.file == origin.file,
            candidate.file in self.include_closure(origin.file),
            candidate.noise is None,
            _common_depth(origin.file, candidate.file),
            -candidate.facts["start"],
        )

    def _indirect(self, function: Function, call: dict, name: str) -> Edge:
        found = []
        for assigned, assigner in self.assigned.get(name, ()):
            origin = self.functions[assigner] if assigner else function
            target = self._function_target(origin, assigned) or next(iter(self.by_name[assigned]), None)
            if target is not None:
                found.append((target.id, assigner))
        if not found:
            return Edge(name, call, [], "external")
        families = frozenset(self.functions[target].name.partition("_")[0] for target, _ in found)
        edge = Edge(name, call, [], "indirect", families=families)
        self._pointer_edges.append((function.id, edge, found))
        return edge

    def _method(self, function: Function, call: dict) -> tuple[list[str], bool]:
        """Resolve ``receiver.method()`` in C++; the flag marks a guess based on the method name."""
        name, receiver = call["name"], call.get("recv", "")
        methods = [f for f in self.by_name.get(name, ()) if f.facts["cls"] and f.language == "cpp"]
        if not methods:
            return [], False
        owner = ""
        if receiver == "this":
            owner = function.facts["cls"]
        elif call.get("recv_type"):
            owner = _class_name(call["recv_type"])
        elif receiver in self.variables_by_name:
            owner = _class_name(self.variables_by_name[receiver][0].facts["type"])
        elif function.facts["cls"]:
            for _, record in self.types.get(function.facts["cls"].rpartition("::")[2], ()):
                for item in record["fields"]:
                    if item["name"] == receiver:
                        owner = _class_name(item["type"])
        if owner and owner != "auto":
            exact = [f for f in methods if f.facts["cls"] == owner or f.facts["cls"].endswith("::" + owner)]
            if exact:
                return [exact[0].id], False
        return [f.id for f in methods], True

    # ---- Python --------------------------------------------------------------------------------

    def _python_edge(self, function: Function, call: dict) -> Edge | None:
        name, receiver = call["name"], call.get("recv", "")
        target: Function | None = None
        if call["kind"] == "direct":
            target = self._python_symbol(function.file, name, function.qualname)
        elif receiver in ("self", "cls"):
            target = self._python_method(function.file, function.facts["cls"], name)
        elif receiver.startswith("super("):
            for base in self._class_record(function.file, function.facts["cls"])[1].get("bases", ()):
                target = target or self._python_method(function.file, base, name)
        elif receiver.startswith("self."):
            attrs = self._class_record(function.file, function.facts["cls"])[1].get("attrs", {})
            if constructed := attrs.get(receiver.removeprefix("self.")):
                target = self._python_method(function.file, constructed, name)
        else:
            imported = self.imports.get(function.file, {}).get(receiver)
            if imported and not imported[1]:
                target = self._python_symbol(imported[0], name)
            else:
                constructed = call.get("recv_type") or next(
                    (v.facts["type"] for v in self.variables_by_name.get(receiver, ()) if v.file == function.file), ""
                )
                target = self._python_method(function.file, constructed or receiver, name)
        if target is not None:
            return Edge(name, call, [target.id], "direct")
        if call["kind"] == "direct" and self._class_record(function.file, name)[1]:
            return None  # A project class without its own constructor runs no project code.
        if call["kind"] == "member" and self.classifier.function(name, external=True) is None:
            methods = [f for f in self.by_name.get(name, ()) if f.language == "python" and f.facts["cls"]]
            if len(methods) == 1 and receiver not in self.imports.get(function.file, {}):
                return Edge(name, call, [methods[0].id], "ambiguous")
        return Edge(name, call, [], "external")

    def _python_symbol(self, path: str, name: str, scope: str = "", depth: int = 0) -> Function | None:
        while scope:
            found = self.functions.get(f"{path}::{scope}.{name}")
            if found and not found.facts["cls"]:
                return found
            scope = scope.rpartition(".")[0]
        if found := self.functions.get(f"{path}::{name}"):
            return found
        if any(p == path and r["kind"] == "class" for p, r in self.types.get(name, ())):
            return self._python_method(path, name, "__init__")
        if depth > 5:
            return None
        imports = self.imports.get(path, {})
        if name in imports and imports[name][1]:
            return self._python_symbol(imports[name][0], imports[name][1], depth=depth + 1)
        for local, (target, _) in imports.items():
            if local.startswith("*") and (found := self._python_symbol(target, name, depth=depth + 1)):
                return found
        return None

    def _class_record(self, path: str, name: str) -> tuple[str, dict]:
        """Locate a class visible from a file, following imports."""
        module, _, short = name.rpartition(".")
        imports = self.imports.get(path, {})
        if module in imports and not imports[module][1]:
            path, name = imports[module][0], short
        elif name in imports and imports[name][1]:
            path, name = imports[name]
        candidates = self.types.get(name, ())
        return next(((p, r) for p, r in candidates if p == path and r["kind"] == "class"), ("", {}))

    def _python_method(self, path: str, cls: str, name: str, depth: int = 0) -> Function | None:
        if not cls or depth > 8:
            return None
        file, record = self._class_record(path, cls)
        if not record:
            return None
        if found := self.functions.get(f"{file}::{record['name']}.{name}"):
            return found
        for base in record.get("bases", ()):
            if found := self._python_method(file, base, name, depth + 1):
                return found
        return None

    # ---- Java ----------------------------------------------------------------------------------

    def _java_class_record(self, path: str, name: str) -> tuple[str, dict]:
        if not name:
            return "", {}
        for candidate_path, record in self.types.get(name, ()):
            if candidate_path == path:
                return candidate_path, record
        imported = self.imports.get(path, {}).get(name)
        if imported:
            for candidate_path, record in self.types.get(imported[1], ()):
                if candidate_path == imported[0]:
                    return candidate_path, record
        return "", {}

    def _java_method(self, path: str, cls: str, name: str, depth: int = 0) -> Function | None:
        if not cls or depth > 8:
            return None
        file_path, record = self._java_class_record(path, cls)
        if not record:
            return None
        if found := self.functions.get(f"{file_path}::{record['name']}.{name}"):
            return found
        # Overloaded methods may have been disambiguated with @line.
        for candidate in self.functions_by_file.get(file_path, ()):
            if candidate.facts["cls"] == record["name"] and candidate.name == name:
                return candidate
        for base in record.get("bases", ()):
            if found := self._java_method(file_path, base, name, depth + 1):
                return found
        return None

    def _java_edge(self, function: Function, call: dict) -> Edge | None:
        name = call["name"]
        recv = call.get("recv", "")
        recv_type = call.get("recv_type", "")
        target: Function | None = None
        if call["kind"] == "direct":
            target = self._java_method(function.file, function.facts["cls"], name)
            if target is None:
                imported = self.imports.get(function.file, {}).get(name)
                if imported:
                    target = self._java_method(imported[0], imported[1], name)
        elif call["kind"] == "new":
            target = self._java_method(function.file, recv_type or name, name)
            if target is None:
                return None  # External constructor or implicit default constructor.
        elif recv == "super":
            _, record = self._java_class_record(function.file, function.facts["cls"])
            for base in record.get("bases", ()):
                if found := self._java_method(function.file, base, name):
                    target = found
                    break
        else:
            if recv_type:
                target = self._java_method(function.file, recv_type, name)
            if target is None and recv and "." not in recv:
                imported = self.imports.get(function.file, {}).get(recv)
                if imported:
                    target = self._java_method(imported[0], imported[1], name)
        if target is not None:
            return Edge(name, call, [target.id], "direct")
        if call["kind"] == "member" and self.classifier.function(name, external=True) is None:
            methods = [f for f in self.by_name.get(name, ()) if f.language == "java"]
            if len(methods) == 1:
                return Edge(name, call, [methods[0].id], "ambiguous")
        return Edge(name, call, [], "external")

    # ---- variables -------------------------------------------------------------------------------

    def _resolve_accesses(self) -> None:
        for function in self.functions.values():
            for access in function.facts["accesses"]:
                variable = self._variable(function, access)
                if variable is None:
                    continue
                if variable.facts["pointer"] and access.get("deref") and access["rw"] != "r":
                    # Writing through a pointer reads the pointer itself.
                    access = {**access, "rw": "r"}
                variable.accesses.append((function.id, access))

    def _variable(self, function: Function, access: dict) -> Variable | None:
        name = access["name"]
        if function.language == "java":
            return None
        if function.language == "python":
            if found := self.variables.get(f"{function.file}::{name}"):
                return found
            imported = self.imports.get(function.file, {}).get(name)
            if imported:
                symbol = imported[1] or access.get("path", "")
                return self.variables.get(f"{imported[0]}::{symbol}")
            return None
        candidates = self.variables_by_name.get(name)
        if not candidates:
            return None
        own = next((v for v in candidates if v.file == function.file), None)
        if own is not None:
            return own
        visible = [
            v
            for v in candidates
            if self.files[v.file]["language"] not in ("python", "java")
            and (not v.facts["static"] or v.file in self.include_closure(function.file))
        ]
        return max(
            visible,
            key=lambda v: (v.noise is None, _common_depth(function.file, v.file)),
            default=None,
        )

    def field_info(self, variable: Variable, path: str) -> dict:
        """Type and volatility of ``variable.path``, following struct fields and typedefs."""
        info = {"type": variable.facts["type"], "volatile": variable.facts["volatile"], "resolved": True}
        type_name = variable.facts["type"].rstrip("*")
        fields: list[dict] | None = None
        info["volatile"] = info["volatile"] or self._volatile_type(type_name)
        for part in path.split(".") if path else ():
            if fields is None:
                record = self._struct(type_name, variable.file)
                if record is None:
                    info["resolved"] = False
                    return info
                fields = record["fields"]
            item = next((f for f in fields if f["name"] == part), None)
            if item is None:
                info["resolved"] = False
                return info
            info["type"] = item["type"] + ("*" if item["pointer"] else "")
            info["volatile"] = info["volatile"] or item["volatile"] or self._volatile_type(item["type"])
            type_name = item["type"]
            fields = item.get("fields")
        return info

    def _struct(self, name: str, origin: str, depth: int = 0) -> dict | None:
        name = _class_name(name)
        candidates = self.types.get(name, [])
        closure = self.include_closure(origin)
        ordered = sorted(candidates, key=lambda c: c[0] not in closure)
        for _, record in ordered:
            if record["kind"] == "typedef":
                if depth < 6 and (found := self._struct(record["alias"], origin, depth + 1)):
                    return found
            elif record["fields"]:
                return record
        return None

    def _volatile_type(self, name: str, depth: int = 0) -> bool:
        if "volatile" in name:
            return True
        for _, record in self.types.get(_class_name(name), ())[:4]:
            if record["kind"] == "typedef":
                if record["volatile"]:
                    return True
                if depth < 6 and record["alias"] != name and self._volatile_type(record["alias"], depth + 1):
                    return True
        return False

    # ---- entries ---------------------------------------------------------------------------------

    def _discover_entries(self) -> list[Entry]:
        entries: dict[str, Entry] = {}

        def add(function: Function, kind: str, detail: str, inferred: bool = False, site: dict | None = None) -> None:
            if function.id not in entries:
                entries[function.id] = Entry(function.id, kind, detail, inferred, function.noise, site)

        for function in self.functions.values():
            name, facts = function.name, function.facts
            if function.language == "python":
                self._python_entry(function, add)
                continue
            if function.language == "java":
                self._java_entry(function, add)
                continue
            if facts["weak"] and function.noise is not None:
                continue
            if facts["cls"]:
                continue
            if name in MAIN_NAMES:
                add(function, "main", "程序入口")
            elif name in ARDUINO_NAMES and function.file.lower().endswith(".ino"):
                add(function, "main", "Arduino 入口")
            elif name in FAULT_HANDLERS:
                add(function, "exception", "内核故障异常")
            elif name in SYSTEM_HANDLERS:
                add(function, "isr", "内核系统中断")
            elif facts["isr"]:
                add(function, "isr", "ISR 宏" if facts["isr"] == "macro" else "interrupt 限定符")
            elif name in self.vectors and not facts["params"]:
                add(function, "isr", "启动文件向量表")
            elif _ISR_NAME.match(name) and not facts["params"]:
                add(function, "isr", "IRQHandler 命名约定")

        for path, facts in self.files.items():
            sites = [(function, call) for function in self.functions_by_file[path] for call in function.facts["calls"]]
            sites += [(None, call) for call in facts["toplevel_calls"]]
            for function, call in sites:
                self._registered_entry(path, function, call, add)

        for function in self.functions.values():
            if function.noise is not None or function.language in ("python", "java"):
                continue
            if _HAL_CALLBACK.match(function.name) and not function.facts["weak"]:
                add(function, "callback", "重写 HAL 弱回调", inferred=True)
            elif (
                _ISR_CONVENTION.search(function.name)
                and not function.facts["params"]
                and not function.callers
                and not function.facts["cls"]
            ):
                add(function, "isr", "ISR 命名约定，未找到注册点", inferred=True)

        ordered = list(entries.values())
        for entry in ordered:
            reached = self.reach(entry.function_id, entry.kind in ISR_KINDS)
            entry.reach = sum(
                1 for fid in reached if fid != entry.function_id and self.functions[fid].noise is None
            )
        for entry in ordered:
            if entry.kind == "isr" and entry.noise is None:
                for fid, state in self.reach(entry.function_id, True).items():
                    if fid in entries and entries[fid].kind == "callback":
                        name = self.functions[entry.function_id].name
                        entries[fid].triggered_by.append({"name": name, "inferred": state.inferred})
        order = list(KIND_LABEL)
        ordered.sort(
            key=lambda e: (e.noise is not None, order.index(e.kind), -e.reach, self.functions[e.function_id].name)
        )
        return ordered

    def _python_entry(self, function: Function, add) -> None:
        name = function.name
        if name == "__main__":
            add(function, "main", '__name__ == "__main__"')
        elif name == "main" and not function.facts["cls"] and "." not in function.qualname:
            add(function, "main", "main() 函数")
        for decorator in function.facts.get("decorators", ()):
            if _ROUTE_DECORATOR.search(decorator) or _COMMAND_DECORATOR.search(decorator):
                add(function, "command", "@" + decorator[:80])

    def _java_entry(self, function: Function, add) -> None:
        facts = function.facts
        if facts["name"] == "main" and facts["static"]:
            add(function, "main", "Java 程序入口")
        for annotation in facts.get("decorators", ()):
            if _ROUTE_DECORATOR.search(annotation):
                add(function, "command", "@" + annotation[:80])
            elif _JAVA_TIMER_DECORATOR.search(annotation):
                add(function, "timer", "@" + annotation[:80])
            elif _JAVA_LISTENER_DECORATOR.search(annotation):
                add(function, "callback", "@" + annotation[:80])
        if facts["name"] == "run" and not facts["params"]:
            _, record = self._java_class_record(function.file, facts["cls"])
            bases = set(record.get("bases", ()))
            if bases & {"Runnable", "Thread", "Callable"}:
                add(function, "task", f"{facts['cls']} 实现并发任务")

    def _registered_entry(self, path: str, function: Function | None, call: dict, add) -> None:
        arguments = call.get("args")
        if not arguments:
            return
        python = self.files[path]["language"] == "python"
        for registration in REGISTRATIONS:
            if not registration.pattern.match(call["name"]):
                continue
            symbol = ""
            if isinstance(registration.argument, str):
                prefix = registration.argument + "="
                symbol = next((a.removeprefix(prefix) for a in arguments if a.startswith(prefix)), "")
            elif registration.argument < len(arguments):
                symbol = arguments[registration.argument]
            if not symbol:
                continue
            target: Function | None
            if python:
                owner = function.facts["cls"] if function else ""
                if symbol.startswith("self."):
                    target = self._python_method(path, owner, symbol.removeprefix("self."))
                else:
                    target = self._python_symbol(path, symbol, function.qualname if function else "")
            else:
                origin = function or Function("", path, self.files[path]["language"], {"cls": ""}, None)
                target = self._function_target(origin, symbol)
            if target is not None:
                site = {"file": path, "line": call["line"], "api": call["name"]}
                add(target, registration.kind, f"由 {call['name']} 注册", site=site)
            return

    def entry_for(self, function_id: str) -> Entry | None:
        return self._entry_by_function.get(function_id)

    # ---- contexts --------------------------------------------------------------------------------

    def reach(self, function_id: str, interrupt: bool) -> dict[str, Reach]:
        """Functions reachable from an entry, with the phase and critical-section state of each path.

        For thread-mode entries, function-pointer edges inside vendor code are not followed: they are where
        HAL drivers keep their completion callbacks, which run in interrupt context.
        """
        key = (function_id, interrupt)
        if key not in self._reach_cache:
            result = self._walk(function_id, interrupt, follow_inferred=True)
            for fid in self._walk(function_id, interrupt, follow_inferred=False):
                result[fid].inferred = False
            self._reach_cache[key] = result
        return self._reach_cache[key]

    def _walk(self, function_id: str, interrupt: bool, follow_inferred: bool) -> dict[str, Reach]:
        result: dict[str, Reach] = defaultdict(Reach)
        split_phases = not interrupt and self.functions[function_id].facts["superloop"]
        start = (function_id, "init" if split_phases else "run", False, None)
        queue = deque([start])
        seen = {start}
        while queue:
            fid, phase, protected, handle = queue.popleft()
            function = self.functions[fid]
            state = result[fid]
            state.phases.add(phase)
            if not protected:
                state.unprotected.add(phase)
            for edge in function.edges:
                if edge.call.get("dead") or (edge.inferred and not follow_inferred):
                    continue
                if not self.follows(function, edge, interrupt) or self.excluded_guard(function, edge, handle):
                    continue
                next_phase = phase
                if split_phases and fid == function_id and edge.call.get("loop"):
                    next_phase = "run"
                next_state = protected or bool(edge.call.get("critical"))
                for target, next_handle in self.successors(function, edge, handle):
                    item = (target, next_phase, next_state, next_handle)
                    if item not in seen:
                        seen.add(item)
                        queue.append(item)
        return dict(result)

    @staticmethod
    def follows(function: Function, edge: Edge, interrupt: bool) -> bool:
        return interrupt or function.noise is None or edge.link != "indirect"

    def contexts(self, function_id: str) -> list[dict]:
        found = []
        for entry in self.entries:
            if entry.noise is not None:
                continue
            if entry.kind == "callback" and entry.triggered_by:
                continue
            state = self.reach(entry.function_id, entry.kind in ISR_KINDS).get(function_id)
            if state is None:
                continue
            phases = set(state.phases)
            if entry.function_id == function_id and self.functions[function_id].facts.get("superloop"):
                phases.add("run")
            found.append(
                {
                    "entry": entry.function_id,
                    "name": self.functions[entry.function_id].name,
                    "kind": entry.kind,
                    "phases": sorted(phases),
                    "inferred": state.inferred,
                }
            )
        return found


def _single(values: set[str] | None) -> str | None:
    return next(iter(values)) if values and len(values) == 1 else None


def _common_depth(a: str, b: str) -> int:
    depth = 0
    for x, y in zip(a.split("/")[:-1], b.split("/")[:-1], strict=False):
        if x != y:
            break
        depth += 1
    return depth


def _class_name(type_text: str) -> str:
    text = re.sub(r"<.*>", "", type_text)
    text = re.sub(r"\b(?:const|volatile|struct|union|enum|class|static|register)\b", " ", text)
    return text.replace("*", " ").replace("&", " ").strip()
