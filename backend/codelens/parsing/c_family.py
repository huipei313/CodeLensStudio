"""Fact extraction for C and C++ from tree-sitter syntax trees."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

import tree_sitter_c
import tree_sitter_cpp
from tree_sitter import Language, Node, Parser

from .masking import mask_source

_LANGUAGES = {
    "c": Language(tree_sitter_c.language()),
    "cpp": Language(tree_sitter_cpp.language()),
}
_PARSER_LOCAL = threading.local()


def _parser(language: str) -> Parser:
    cache: dict[str, Parser] | None = getattr(_PARSER_LOCAL, "parsers", None)
    if cache is None:
        cache = {}
        _PARSER_LOCAL.parsers = cache
    parser = cache.get(language)
    if parser is None:
        parser = Parser(_LANGUAGES[language])
        cache[language] = parser
    return parser

_CRITICAL_ENTER = re.compile(
    r"enter_?critical|critical_?(?:section_?)?enter"
    r"|(?:disable|lock)_?(?:global_?)?(?:irqs?|interrupts?)(?![a-z])"
    r"|(?:irqs?|interrupts?)_?(?:disable|lock|save)|set_interrupt_mask"
    r"|^noInterrupts$|^_*cli$|^_*dint$|^spin_lock_irqsave$",
    re.IGNORECASE,
)
_CRITICAL_EXIT = re.compile(
    r"exit_?critical|leave_?critical|critical_?(?:section_?)?exit"
    r"|(?:enable|unlock|restore)_?(?:global_?)?(?:irqs?|interrupts?)(?![a-z])"
    r"|(?:irqs?|interrupts?)_?(?:enable|unlock|restore)|clear_interrupt_mask"
    r"|^interrupts$|^_*sei$|^_*eint$|^spin_unlock_irqrestore$",
    re.IGNORECASE,
)
_MASK_REGISTER = re.compile(r"^__set_(?:PRIMASK|BASEPRI|BASEPRI_MAX|FAULTMASK)$")

_FIRST_ARG_WRITERS = {
    "memcpy", "memmove", "memset", "strcpy", "strncpy", "strcat", "strncat",
    "sprintf", "snprintf", "vsprintf", "vsnprintf", "bzero",
}  # fmt: skip

_IDENTIFIER = re.compile(rb"[A-Za-z_]\w*")
_CALL_IN_TEXT = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_POLL_COND = re.compile(
    r"->|\b(?:FLAG|SR|ISR|STATUS|BUSY|RDY|READY)\b|GetFlag|GetState|GetStatus|IsActiveFlag",
    re.IGNORECASE,
)
_TIMEOUT_HINT = re.compile(
    r"(?i)\b(?:timeout|tick|cnt|count|retry|retries|limit|deadline|elapsed|expire)\b|GetTick|\+\+|--|<=|>=|(?<!<)<(?!<)|(?<![->])>(?!>)"
)
_TRACKED_STATUS_CALL = re.compile(
    r"^(?:HAL_(?:UART|USART|LPUART|SPI|I2C|FMPI2C|SMBUS|I2S|SAI|CAN|FDCAN|QSPI|OSPI|SD|MMC|NAND|FLASH|ADC|DAC|TIM|DMA|RTC|CRC|RNG|CRYP|HASH|IWDG|WWDG|PWR|RCC|ETH|PCD|HCD|SDRAM|SRAM|NOR)\w*_"
    r"(?:Init|DeInit|Start|Stop|Transmit|Receive|TransmitReceive|Read|Write|ReadBlocks|WriteBlocks|Mem_Read|Mem_Write|Program|Erase|Config\w*|Calibration_Start|PollFor\w*|Set\w*)"
    r"|xQueue(?:Send|SendToBack|SendToFront|Receive|Overwrite)"
    r"|xSemaphore(?:Take|Give)"
    r"|os(?:Mutex|Semaphore|MessageQueue)(?:Acquire|Release|Put|Get)"
    r"|fopen|fread|fwrite|fseek|remove|rename)$"
)
_LOWER_IDENT = re.compile(r"\b[A-Za-z_]*[a-z][A-Za-z0-9_]*\b")
_ZERO_EXIT_COND = re.compile(
    r"^\(*\s*(?:!\s*([A-Za-z_][\w.>\-\[\]]*)|([A-Za-z_][\w.>\-\[\]]*)\s*(?:==|<=)\s*0[uUlLfF.]*|0[uUlLfF.]*\s*(?:==|>=)\s*([A-Za-z_][\w.>\-\[\]]*))\s*\)*$"
)
_C_KEYWORDS = {
    "if", "for", "while", "switch", "return", "sizeof", "do", "else", "case", "defined", "void", "int",
    "char", "float", "double", "long", "short", "unsigned", "signed", "struct", "union", "enum", "const",
    "volatile", "static", "typeof", "__typeof__", "_Static_assert", "static_assert", "alignof", "decltype",
}  # fmt: skip
_TRUE_LITERAL = re.compile(r"^\(*\s*(?:1[uUlL]*|true|TRUE)\s*\)*$")
_FALSE_LITERAL = re.compile(r"^\(*\s*0[uUlL]*\s*\)*$")
_JUMPS = {"return_statement", "break_statement", "continue_statement", "goto_statement", "throw_statement"}
_CONTAINERS = {
    "translation_unit", "preproc_ifdef", "preproc_if", "preproc_else", "preproc_elif", "preproc_elifdef",
    "linkage_specification", "declaration_list", "template_declaration", "ERROR", "export_declaration",
}  # fmt: skip


def _squash(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(slots=True)
class _Body:
    """Mutable traversal state for one function body."""

    calls: list[dict] = field(default_factory=list)
    accesses: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    seen: set[tuple] = field(default_factory=set)
    scopes: list[dict[str, str]] = field(default_factory=list)
    guards: list[list] = field(default_factory=list)
    zero_checked: set[str] = field(default_factory=set)
    critical: int = 0
    dead: bool = False
    superloop: bool = False
    has_superloop: bool = False

    def is_local(self, name: str) -> bool:
        return any(name in scope for scope in self.scopes)

    def type_of(self, name: str) -> str:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return ""


class CFamilyExtractor:
    def __init__(self, text: str, language: str):
        self.language = language
        self.source = text.encode("utf-8", "replace")
        self.masked = mask_source(self.source)
        self.tree = _parser(language).parse(self.masked.data)
        self.functions: list[dict] = []
        self.types: list[dict] = []
        self.macros: list[dict] = []
        self.globals: list[dict] = []
        self.includes: list[dict] = []
        self.toplevel_calls: list[dict] = []
        self.fnptr_assigns: list[dict] = []
        self.scope: list[str] = []
        self.class_depth = 0

    # ---- helpers -------------------------------------------------------------------------------

    def text(self, node: Node | None) -> str:
        """Original source text of a node (before masking)."""
        if node is None:
            return ""
        return self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def masked_text(self, node: Node | None) -> str:
        if node is None:
            return ""
        return self.masked.data[node.start_byte : node.end_byte].decode("utf-8", "replace")

    def marks(self, node: Node, end: int | None = None) -> set[str]:
        """Masked compiler tokens that belong to a declaration, including those just before it."""
        previous = node.prev_sibling
        if previous is not None:
            start = previous.end_byte
        else:
            # The root node starts at its first token, which excludes masked text at the top of the file.
            start = node.parent.start_byte if node.parent is not None and node.parent.parent is not None else 0
        return self.masked.marks_between(start, end if end is not None else node.end_byte)

    @staticmethod
    def line(node: Node) -> int:
        return node.start_point[0] + 1

    @staticmethod
    def end_line(node: Node) -> int:
        row, column = node.end_point
        return row if column == 0 and row > node.start_point[0] else row + 1

    # ---- file scope ----------------------------------------------------------------------------

    def extract(self) -> dict:
        self._visit_children(self.tree.root_node)
        return {
            "functions": self.functions,
            "types": self.types,
            "macros": self.macros,
            "globals": self.globals,
            "includes": self.includes,
            "toplevel_calls": self.toplevel_calls,
            "fnptr_assigns": self.fnptr_assigns,
            "has_errors": self.tree.root_node.has_error,
        }

    def _visit_children(self, node: Node) -> None:
        for child in node.named_children:
            self._visit_top(child)

    def _visit_top(self, node: Node) -> None:
        kind = node.type
        if kind == "function_definition":
            self._function(node)
        elif kind == "declaration":
            self._global_declaration(node)
        elif kind == "type_definition":
            self._typedef(node)
        elif kind in ("struct_specifier", "union_specifier", "enum_specifier", "class_specifier"):
            self._type(node)
        elif kind in ("preproc_def", "preproc_function_def"):
            self._macro(node)
        elif kind == "preproc_include":
            self._include(node)
        elif kind == "preproc_if" and self._is_disabled(node):
            alternative = node.child_by_field_name("alternative")
            if alternative is not None:
                self._visit_top(alternative)
        elif kind == "namespace_definition":
            name = self.text(node.child_by_field_name("name"))
            body = node.child_by_field_name("body")
            if body is not None:
                if name:
                    self.scope.append(name)
                self._visit_children(body)
                if name:
                    self.scope.pop()
        elif kind in _CONTAINERS:
            self._visit_children(node)
        elif kind == "expression_statement" and node.named_child_count:
            call = node.named_children[0]
            if call.type == "call_expression":
                body = _Body(scopes=[{}])
                self._expression(call, body)
                self.toplevel_calls.extend(body.calls[:1])

    def _is_disabled(self, node: Node) -> bool:
        condition = node.child_by_field_name("condition")
        return condition is not None and bool(_FALSE_LITERAL.match(self.masked_text(condition)))

    def _include(self, node: Node) -> None:
        path = node.child_by_field_name("path")
        if path is None:
            return
        raw = self.text(path)
        self.includes.append(
            {"target": raw.strip('<>"'), "system": raw.startswith("<"), "line": self.line(node)}
        )

    def _macro(self, node: Node) -> None:
        name = self.text(node.child_by_field_name("name"))
        value = self.text(node.child_by_field_name("value")).replace("\\\n", " ")
        is_function = node.type == "preproc_function_def"
        macro = {"name": name, "line": self.line(node), "value": _squash(value), "fn": is_function}
        calls = [c for c in dict.fromkeys(_CALL_IN_TEXT.findall(value)) if c not in _C_KEYWORDS and c != name]
        if calls:
            macro["calls"] = calls
        elif re.fullmatch(r"\s*[A-Za-z_]\w*\s*", value):
            macro["alias"] = value.strip()
        self.macros.append(macro)

    # ---- types ---------------------------------------------------------------------------------

    def _typedef(self, node: Node) -> None:
        type_node = node.child_by_field_name("type")
        names = [self._declarator_name(d) for d in node.children_by_field_name("declarator")]
        names = [n for n in names if n]
        volatile = "volatile" in self.marks(node) and type_node is not None and not type_node.child_count
        volatile = volatile or any(c.type == "type_qualifier" and c.text == b"volatile" for c in node.children)
        if (
            type_node is not None
            and type_node.type in ("struct_specifier", "union_specifier", "enum_specifier")
            and type_node.child_by_field_name("body") is not None
        ):
            self._type(type_node, names, node)
            return
        for name in names:
            self.types.append(
                {
                    "name": name,
                    "kind": "typedef",
                    "line": self.line(node),
                    "end": self.end_line(node),
                    "alias": _squash(self.text(type_node)),
                    "volatile": volatile,
                    "fields": [],
                }
            )

    def _type(self, node: Node, typedef_names: list[str] | None = None, outer: Node | None = None) -> None:
        body = node.child_by_field_name("body")
        if body is None:
            return
        outer = outer or node
        tag = self.text(node.child_by_field_name("name"))
        kind = node.type.removesuffix("_specifier")
        names = typedef_names or ([tag] if tag else [])
        record = {
            "name": names[0] if names else "",
            "aliases": [n for n in [*names[1:], tag] if n and n != (names[0] if names else "")],
            "kind": kind,
            "line": self.line(outer),
            "end": self.end_line(outer),
            "fields": [],
        }
        if kind == "enum":
            record["members"] = [
                self.text(e.child_by_field_name("name")) for e in body.named_children if e.type == "enumerator"
            ]
        else:
            self._class_body(body, tag, record)
        if record["name"]:
            self.types.append(record)

    def _class_body(self, body: Node, tag: str, record: dict) -> None:
        if tag:
            self.scope.append(tag)
        self.class_depth += 1
        for child in body.named_children:
            self._class_member(child, record)
        self.class_depth -= 1
        if tag:
            self.scope.pop()

    def _class_member(self, node: Node, record: dict) -> None:
        kind = node.type
        if kind == "function_definition":
            self._function(node)
        elif kind == "field_declaration":
            type_node = node.child_by_field_name("type")
            volatile = self._has_qualifier(node, "volatile")
            nested: dict | None = None
            if type_node is not None and type_node.type in ("struct_specifier", "union_specifier", "class_specifier"):
                nested_body = type_node.child_by_field_name("body")
                if nested_body is not None:
                    nested = {"fields": []}
                    self._class_body(nested_body, "", nested)
                    if not node.children_by_field_name("declarator"):
                        record["fields"].extend(nested["fields"])
            for declarator in node.children_by_field_name("declarator"):
                name = self._declarator_name(declarator)
                if not name or (self._is_function_declarator(declarator) and not self._has_pointer(declarator)):
                    continue
                entry = {
                    "name": name,
                    "type": self._type_text(type_node),
                    "line": self.line(declarator),
                    "volatile": volatile,
                    "pointer": self._has_pointer(declarator),
                }
                if nested is not None:
                    entry["fields"] = nested["fields"]
                    entry["type"] = type_node.type.removesuffix("_specifier")
                record["fields"].append(entry)
        elif kind in ("preproc_ifdef", "preproc_if", "preproc_else", "template_declaration"):
            for child in node.named_children:
                self._class_member(child, record)
        elif kind in ("struct_specifier", "class_specifier", "union_specifier", "enum_specifier"):
            self._type(node)

    def _type_text(self, node: Node | None) -> str:
        if node is None:
            return ""
        if node.type in ("struct_specifier", "union_specifier", "enum_specifier", "class_specifier"):
            tag = self.text(node.child_by_field_name("name"))
            return f"{node.type.removesuffix('_specifier')} {tag}".strip()
        return _squash(self.text(node))

    def _has_qualifier(self, node: Node, qualifier: str) -> bool:
        if any(c.type == "type_qualifier" and self.text(c) == qualifier for c in node.children):
            return True
        return qualifier == "volatile" and "volatile" in self.marks(node)

    # ---- declarators ---------------------------------------------------------------------------

    def _declarator_name(self, node: Node | None) -> str:
        while node is not None:
            if node.type in ("identifier", "field_identifier", "type_identifier", "primitive_type"):
                return self.masked_text(node)
            if node.type in ("qualified_identifier", "destructor_name", "operator_name", "operator_cast"):
                return _squash(self.masked_text(node)).replace(" ", "")
            if node.type == "template_function":
                node = node.child_by_field_name("name")
                continue
            inner = node.child_by_field_name("declarator")
            if inner is None:
                inner = next(
                    (c for c in node.named_children if c.type.endswith(("declarator", "identifier"))), None
                )
            node = inner
        return ""

    @staticmethod
    def _function_declarator(node: Node | None) -> Node | None:
        while node is not None:
            if node.type == "function_declarator":
                return node
            inner = node.child_by_field_name("declarator")
            if inner is None and node.type in ("reference_declarator", "parenthesized_declarator"):
                inner = node.named_children[0] if node.named_children else None
            node = inner
        return None

    def _is_function_declarator(self, node: Node) -> bool:
        return self._function_declarator(node) is not None

    @staticmethod
    def _has_pointer(node: Node | None) -> bool:
        while node is not None:
            if node.type == "pointer_declarator":
                return True
            inner = node.child_by_field_name("declarator")
            if inner is None and node.type == "parenthesized_declarator" and node.named_children:
                inner = node.named_children[0]
            node = inner
        return False

    def _global_declaration(self, node: Node) -> None:
        type_node = node.child_by_field_name("type")
        if type_node is not None and type_node.type in (
            "struct_specifier", "union_specifier", "enum_specifier", "class_specifier",
        ):  # fmt: skip
            self._type(type_node)
        storage = {self.text(c) for c in node.children if c.type == "storage_class_specifier"}
        volatile = self._has_qualifier(node, "volatile")
        const = self._has_qualifier(node, "const") or self._has_qualifier(node, "constexpr")
        for declarator in node.children_by_field_name("declarator"):
            target = declarator
            value = None
            if declarator.type == "init_declarator":
                target = declarator.child_by_field_name("declarator")
                value = declarator.child_by_field_name("value")
            pointer = self._has_pointer(target)
            if self._is_function_declarator(target) and not pointer:
                continue
            name = self._declarator_name(target)
            if not name or not re.fullmatch(r"[\w:]+", name):
                continue
            self_volatile, self_const = volatile, const
            if pointer:
                qualifiers = self._pointer_qualifiers(target)
                self_volatile, self_const = "volatile" in qualifiers, "const" in qualifiers
            record = {
                "name": name,
                "type": self._type_text(type_node) + ("*" if pointer else ""),
                "line": self.line(target),
                "volatile": self_volatile,
                "const": self_const,
                "static": "static" in storage,
                "extern": "extern" in storage and value is None,
                "pointer": pointer,
                "pointee_volatile": pointer and volatile,
                "array": self._is_array(target),
                "scope": "::".join(self.scope),
            }
            if value is not None:
                self._initializer_references(value, name)
            self.globals.append(record)

    def _pointer_qualifiers(self, node: Node | None) -> set[str]:
        found: set[str] = set()
        while node is not None:
            if node.type == "pointer_declarator":
                found |= {self.text(c) for c in node.children if c.type == "type_qualifier"}
                inner = node.child_by_field_name("declarator")
                end = inner.start_byte if inner is not None else node.end_byte
                found |= self.masked.marks_between(node.start_byte, end)
            inner = node.child_by_field_name("declarator")
            if inner is None and node.type == "parenthesized_declarator" and node.named_children:
                inner = node.named_children[0]
            node = inner
        return found

    @staticmethod
    def _is_array(node: Node | None) -> bool:
        while node is not None:
            if node.type == "array_declarator":
                return True
            node = node.child_by_field_name("declarator")
        return False

    def _initializer_references(self, value: Node, owner: str) -> None:
        """Function tables: remember which identifiers an aggregate or pointer initialiser mentions."""
        raw = self.masked.data[value.start_byte : value.end_byte]
        if value.type == "initializer_list":
            for match in re.finditer(rb"\.\s*(\w+)\s*=\s*&?\s*([A-Za-z_]\w*)\s*(?=[,}\n])", raw):
                self.fnptr_assigns.append(
                    {
                        "field": match.group(1).decode(),
                        "target": match.group(2).decode(),
                        "line": self.line(value) + raw.count(b"\n", 0, match.start()),
                    }
                )
        elif value.type not in ("identifier", "pointer_expression"):
            return
        names = {n.decode() for n in _IDENTIFIER.findall(raw)}
        for name in sorted(names - _C_KEYWORDS):
            self.fnptr_assigns.append({"field": owner, "target": name, "line": self.line(value)})

    # ---- functions -----------------------------------------------------------------------------

    def _function(self, node: Node) -> None:
        body_node = node.child_by_field_name("body")
        declarator = node.child_by_field_name("declarator")
        if body_node is None or declarator is None:
            return
        fn_declarator = self._function_declarator(declarator)
        name = self._declarator_name(fn_declarator or declarator)
        if not name or name in _C_KEYWORDS:
            return
        marks = self.marks(node, body_node.start_byte)
        storage = {self.text(c) for c in node.children if c.type == "storage_class_specifier"}
        qualname = "::".join([*self.scope, name])
        owner = qualname.rpartition("::")[0]

        body = _Body(scopes=[{}])
        params = []
        parameter_list = fn_declarator.child_by_field_name("parameters") if fn_declarator is not None else None
        if parameter_list is not None:
            for param in parameter_list.named_children:
                if param.type not in ("parameter_declaration", "optional_parameter_declaration"):
                    continue
                param_type = self._type_text(param.child_by_field_name("type"))
                param_declarator = param.child_by_field_name("declarator")
                param_name = self._declarator_name(param_declarator)
                if self._has_pointer(param_declarator) or (
                    param_declarator is not None and param_declarator.type == "abstract_pointer_declarator"
                ):
                    param_type += "*"
                if param_type == "void" and not param_name:
                    continue
                params.append({"name": param_name, "type": param_type})
                if param_name:
                    body.scopes[0][param_name] = param_type

        for child in node.named_children:
            if child.type == "field_initializer_list":
                self._expression(child, body)
        self._statement(body_node, body)

        start_node = node
        if node.parent is not None and node.parent.type == "template_declaration":
            start_node = node.parent
        isr = "macro" if "isr-macro" in marks else "qualifier" if "interrupt" in marks else None
        self.functions.append(
            {
                "name": name.rpartition("::")[2],
                "qualname": qualname,
                "cls": owner,
                "start": self.line(start_node),
                "end": self.end_line(node),
                "body": self.line(body_node),
                "signature": _squash(
                    self.source[start_node.start_byte : body_node.start_byte].decode("utf-8", "replace"), 240
                ),
                "params": params,
                "static": "static" in storage or "static" in marks,
                "weak": "weak" in marks,
                "isr": isr,
                "doc": self._leading_comment(start_node),
                "calls": body.calls,
                "accesses": body.accesses,
                "checks": body.checks,
                "superloop": body.has_superloop,
            }
        )

    def _leading_comment(self, node: Node) -> str:
        parts = []
        previous = node.prev_named_sibling
        next_line = node.start_point[0]
        while previous is not None and previous.type == "comment" and next_line - previous.end_point[0] <= 1:
            parts.append(self.text(previous))
            next_line = previous.start_point[0]
            previous = previous.prev_named_sibling
        text = "\n".join(reversed(parts))
        lines = [re.sub(r"^\s*(?:/\*+!?<?|\*+/|//+!?<?|\*)\s?|\s*\*+/\s*$", "", raw) for raw in text.split("\n")]
        text = "\n".join(line.rstrip() for line in lines if line.strip(" *-=/"))
        if re.fullmatch(r"\s*USER CODE (?:BEGIN|END).*", text):
            return ""
        return text[:600]

    # ---- statements ----------------------------------------------------------------------------

    def _block(self, children: list[Node], body: _Body) -> None:
        """Visit sibling statements in order, tracking code made unreachable by a jump."""
        outer_dead = body.dead
        saved_checked = set(body.zero_checked)
        for child in children:
            if child.type in ("labeled_statement", "case_statement"):
                body.dead = outer_dead
            self._statement(child, body)
            if child.type in _JUMPS:
                body.dead = True
        body.dead = outer_dead
        body.zero_checked = saved_checked

    def _branch(self, node: Node | None, guard: list, body: _Body) -> None:
        if node is None:
            return
        critical = body.critical
        body.guards.append(guard)
        self._statement(node, body)
        body.guards.pop()
        last = node
        if node.type == "compound_statement" and node.named_children:
            last = next((c for c in reversed(node.named_children) if c.type != "comment"), node)
        if last.type in _JUMPS:
            body.critical = critical

    def _statement(self, node: Node, body: _Body) -> None:
        kind = node.type
        if kind == "compound_statement":
            body.scopes.append({})
            self._block(node.named_children, body)
            body.scopes.pop()
        elif kind == "if_statement" and "atomic" in self.masked.marks_between(node.start_byte, node.start_byte + 1):
            body.critical += 1
            self._statement(node.child_by_field_name("consequence"), body)
            body.critical -= 1
        elif kind == "if_statement":
            condition = node.child_by_field_name("condition")
            self._expression(condition, body)
            text = _squash(self.text(condition).strip()[1:-1] if condition is not None else "", 120)
            line = self.line(node)
            consequence = node.child_by_field_name("consequence")
            if condition is None or not _FALSE_LITERAL.match(self.masked_text(condition)):
                self._branch(consequence, ["if", text, line], body)
            alternative = node.child_by_field_name("alternative")
            if alternative is not None:
                inner = alternative.named_children[-1] if alternative.type == "else_clause" else alternative
                self._branch(inner, ["else", text, line], body)
            elif (
                consequence is not None
                and self._always_exits(consequence)
                and (zero_var := self._zero_guard_target(text))
            ):
                body.zero_checked.add(zero_var)
        elif kind == "while_statement":
            condition = node.child_by_field_name("condition")
            self._expression(condition, body)
            endless = condition is not None and bool(_TRUE_LITERAL.match(self.masked_text(condition)))
            text = _squash(self.text(condition).strip()[1:-1], 120)
            loop_body = node.child_by_field_name("body")
            if not endless and loop_body is not None:
                self._check_busy_wait(self.line(node), text, loop_body, body)
            self._loop(loop_body, ["while", text, self.line(node)], endless, body)
        elif kind == "do_statement":
            condition = node.child_by_field_name("condition")
            condition_text = self.masked_text(condition)
            text = _squash(self.text(condition).strip()[1:-1], 120)
            loop_body = node.child_by_field_name("body")
            if _FALSE_LITERAL.match(condition_text):
                self._statement(loop_body, body)
            else:
                endless = bool(_TRUE_LITERAL.match(condition_text))
                if not endless and loop_body is not None:
                    self._check_busy_wait(self.line(node), text, loop_body, body)
                self._loop(loop_body, ["do-while", text, self.line(node)], endless, body)
            self._expression(condition, body)
        elif kind == "for_statement":
            body.scopes.append({})
            initializer = node.child_by_field_name("initializer")
            condition = node.child_by_field_name("condition")
            update = node.child_by_field_name("update")
            if initializer is not None:
                self._statement(initializer, body)
            self._expression(condition, body)
            header = "; ".join(
                _squash(self.text(part).rstrip("; "), 60) for part in (initializer, condition, update)
            )
            endless = condition is None or bool(_TRUE_LITERAL.match(self.masked_text(condition)))
            self._loop(node.child_by_field_name("body"), ["for", header, self.line(node)], endless, body)
            self._expression(update, body)
            body.scopes.pop()
        elif kind == "for_range_loop":
            body.scopes.append({self._declarator_name(node.child_by_field_name("declarator")): "auto"})
            self._expression(node.child_by_field_name("right"), body)
            text = _squash(self.text(node.child_by_field_name("right")), 120)
            self._loop(node.child_by_field_name("body"), ["for", text, self.line(node)], False, body)
            body.scopes.pop()
        elif kind == "switch_statement":
            condition = node.child_by_field_name("condition")
            self._expression(condition, body)
            switch_text = _squash(self.text(condition).strip()[1:-1], 120) if condition is not None else ""
            switch_body = node.child_by_field_name("body")
            if switch_body is not None:
                self._check_switch_default(self.line(node), switch_text, switch_body, body)
            body.guards.append(["switch", switch_text, self.line(node)])
            self._statement(switch_body, body)
            body.guards.pop()
        elif kind == "case_statement":
            value = node.child_by_field_name("value")
            label = _squash(self.text(value), 80) if value is not None else "default"
            self._expression(value, body)
            body.guards.append(["case", label, self.line(node)])
            critical = body.critical
            statements = [c for c in node.named_children if value is None or c.id != value.id]
            self._block(statements, body)
            body.critical = critical
            body.guards.pop()
        elif kind == "declaration":
            self._local_declaration(node, body)
        elif kind == "preproc_if" and self._is_disabled(node):
            alternative = node.child_by_field_name("alternative")
            if alternative is not None:
                self._statement(alternative, body)
        elif kind in ("preproc_ifdef", "preproc_if", "preproc_else", "preproc_elif", "preproc_elifdef"):
            skip = {
                part.id
                for part in (node.child_by_field_name("name"), node.child_by_field_name("condition"))
                if part is not None
            }
            self._block([c for c in node.named_children if c.id not in skip], body)
        elif kind in ("preproc_def", "preproc_function_def"):
            self._macro(node)
        elif kind in ("comment", "type_definition", "struct_specifier", "union_specifier", "enum_specifier"):
            return
        elif kind == "catch_clause":
            self._branch(node.child_by_field_name("body"), ["catch", "", self.line(node)], body)
        elif kind in _JUMPS or kind in ("expression_statement", "labeled_statement", "try_statement", "else_clause"):
            if kind == "expression_statement" and node.named_child_count == 1 and node.named_children[0].type == "call_expression":
                self._check_unchecked_call(node.named_children[0], body)
            for child in node.named_children:
                if child.type.endswith(("statement", "clause")):
                    self._statement(child, body)
                else:
                    self._expression(child, body)
        elif kind == "ERROR":
            for child in node.named_children:
                self._statement(child, body)
        else:
            self._expression(node, body)

    def _loop(self, node: Node | None, guard: list, endless: bool, body: _Body) -> None:
        if node is None:
            return
        outer = body.superloop
        if endless:
            guard = ["loop", "", guard[2]]
            if node.named_children:
                body.superloop = True
                body.has_superloop = True
        self._branch(node, guard, body)
        body.superloop = outer

    def _local_declaration(self, node: Node, body: _Body) -> None:
        type_text = self._type_text(node.child_by_field_name("type"))
        is_extern = any(c.type == "storage_class_specifier" and self.text(c) == "extern" for c in node.children)
        for declarator in node.children_by_field_name("declarator"):
            target = declarator
            if declarator.type == "init_declarator":
                target = declarator.child_by_field_name("declarator")
                self._expression(declarator.child_by_field_name("value"), body)
            elif declarator.type == "array_declarator":
                self._expression(declarator.child_by_field_name("size"), body)
            name = self._declarator_name(target)
            if name and not is_extern and not (self._is_function_declarator(target) and not self._has_pointer(target)):
                body.scopes[-1][name] = type_text

    # ---- expressions ---------------------------------------------------------------------------

    def _expression(self, node: Node | None, body: _Body) -> None:
        if node is None:
            return
        kind = node.type
        if kind == "identifier":
            name = self.masked_text(node)
            if name in ("DINT", "EINT"):
                self._update_critical(name, None, body, body.critical)
            else:
                self._access(node, "r", body)
        elif kind == "call_expression":
            self._call(node, body)
        elif kind == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            operator = node.child_by_field_name("operator")
            self._expression(right, body)
            if operator is not None and operator.type in ("/=", "%="):
                self._check_division(self.line(node), operator.type, right, body)
            self._access(left, "w" if operator is None or operator.type == "=" else "rw", body)
            self._remember_function_pointer(left, right)
        elif kind == "binary_expression":
            operator = node.child_by_field_name("operator")
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            op_text = operator.type if operator is not None else ""
            if op_text == "&&" and left is not None:
                cond_text = _squash(self.text(left), 120)
                self._expression(left, body)
                body.guards.append(["if", cond_text, self.line(node)])
                self._expression(right, body)
                body.guards.pop()
                return
            self._expression(left, body)
            self._expression(right, body)
            if op_text in ("/", "%"):
                self._check_division(self.line(node), op_text, right, body)
        elif kind == "conditional_expression":
            condition = node.child_by_field_name("condition")
            consequence = node.child_by_field_name("consequence")
            alternative = node.child_by_field_name("alternative")
            cond_text = _squash(self.text(condition), 120) if condition is not None else ""
            self._expression(condition, body)
            body.guards.append(["if", cond_text, self.line(node)])
            self._expression(consequence, body)
            body.guards.pop()
            body.guards.append(["else", cond_text, self.line(node)])
            self._expression(alternative, body)
            body.guards.pop()
        elif kind == "update_expression":
            self._access(node.child_by_field_name("argument"), "rw", body)
        elif kind in ("field_expression", "subscript_expression"):
            self._access(node, "r", body)
        elif kind == "pointer_expression":
            operator = node.child_by_field_name("operator")
            if operator is not None and operator.type == "&":
                self._access(node.child_by_field_name("argument"), "addr", body)
            else:
                self._access(node, "r", body)
        elif kind == "new_expression":
            name = self.masked_text(node.child_by_field_name("type"))
            self._record_call(node, name, "new", "", node.child_by_field_name("arguments"), body)
            self._expression(node.child_by_field_name("arguments"), body)
        elif kind == "delete_expression":
            self._record_call(node, "delete", "direct", "", None, body)
            for child in node.named_children:
                self._expression(child, body)
        elif kind == "lambda_expression":
            body.scopes.append({})
            self._statement(node.child_by_field_name("body"), body)
            body.scopes.pop()
        elif kind == "compound_statement":
            self._statement(node, body)
        elif kind == "declaration":
            self._local_declaration(node, body)
        elif kind in ("sizeof_expression", "comment", "type_descriptor", "string_literal", "field_identifier"):
            return
        else:
            for child in node.named_children:
                self._expression(child, body)

    # ---- functional code checks ---------------------------------------------------------------

    @staticmethod
    def _compact_expr(text: str) -> str:
        return re.sub(r"\s+", "", text)

    @staticmethod
    def _always_exits(node: Node) -> bool:
        if node.type in _JUMPS:
            return True
        if node.type == "compound_statement":
            last = next((c for c in reversed(node.named_children) if c.type != "comment"), None)
            return last is not None and last.type in _JUMPS
        return False

    @classmethod
    def _zero_guard_target(cls, cond_text: str) -> str | None:
        match = _ZERO_EXIT_COND.match(cond_text.strip())
        if not match:
            return None
        ident = match.group(1) or match.group(2) or match.group(3)
        return cls._compact_expr(ident) if ident else None

    @staticmethod
    def _has_exit_stmt(node: Node) -> bool:
        stack = [node]
        while stack:
            current = stack.pop()
            if current.type in ("break_statement", "return_statement", "goto_statement", "throw_statement"):
                return True
            if current.type not in ("switch_statement", "while_statement", "do_statement", "for_statement"):
                stack.extend(current.named_children)
        return False

    def _check_busy_wait(self, line: int, cond_text: str, loop_body: Node, body: _Body) -> None:
        if body.dead or not _POLL_COND.search(cond_text):
            return
        body_text = self.text(loop_body)
        if _TIMEOUT_HINT.search(cond_text) or _TIMEOUT_HINT.search(body_text):
            return
        if self._has_exit_stmt(loop_body):
            return
        body.checks.append({"kind": "busy_wait", "line": line, "expr": _squash(cond_text, 80)})

    def _check_switch_default(self, line: int, cond_text: str, switch_body: Node, body: _Body) -> None:
        if body.dead:
            return
        explicit_cases = 0
        has_default = False

        def scan(container: Node) -> None:
            nonlocal explicit_cases, has_default
            for child in container.named_children:
                if child.type == "case_statement":
                    if child.child_by_field_name("value") is None:
                        has_default = True
                    else:
                        explicit_cases += 1
                elif child.type in ("preproc_ifdef", "preproc_if", "preproc_else", "preproc_elif", "preproc_elifdef"):
                    scan(child)

        scan(switch_body)
        if explicit_cases >= 2 and not has_default:
            body.checks.append(
                {"kind": "switch_no_default", "line": line, "expr": _squash(cond_text, 60), "cases": explicit_cases}
            )

    def _check_unchecked_call(self, call_node: Node, body: _Body) -> None:
        if body.dead:
            return
        callee_node = call_node.child_by_field_name("function")
        if callee_node is None or callee_node.type != "identifier":
            return
        callee = self.masked_text(callee_node)
        if _TRACKED_STATUS_CALL.match(callee):
            body.checks.append({"kind": "unchecked_call", "line": self.line(call_node), "callee": callee})

    def _is_divisor_guarded(self, divisor_compact: str, body: _Body) -> bool:
        if divisor_compact in body.zero_checked:
            return True
        esc = re.escape(divisor_compact)
        for kind, guard_text, _ in body.guards:
            compact = self._compact_expr(guard_text)
            if divisor_compact not in compact:
                continue
            if kind in ("if", "while", "do-while", "for") and re.search(
                rf"(?:^|[&(]){esc}(?:!=0|>0|>=1|&&|$|\))|(?:0!=|0<){esc}|fabs[fl]?\({esc}\)|{esc}>\s*0",
                compact,
            ):
                return True
            if kind == "else" and re.search(
                rf"(?:^|[&|(!])!{esc}(?:$|[&|)])|{esc}(?:==0|<=0)|(?:0==|0>=){esc}",
                compact,
            ):
                return True
        return False

    def _check_division(self, line: int, op: str, right: Node | None, body: _Body) -> None:
        if body.dead or right is None:
            return
        node = right
        while node.type in ("parenthesized_expression", "cast_expression"):
            inner = node.child_by_field_name("value") or (node.named_children[0] if node.named_children else None)
            if inner is None:
                return
            node = inner
        if node.type in ("number_literal", "char_literal", "sizeof_expression", "null", "true", "false"):
            return
        raw = self.text(node)
        if not _LOWER_IDENT.search(raw):
            return
        compact = self._compact_expr(raw)
        if not compact or self._is_divisor_guarded(compact, body):
            return
        body.checks.append({"kind": "division", "line": line, "op": op, "divisor": _squash(raw, 60)})

    def _remember_function_pointer(self, left: Node | None, right: Node | None) -> None:
        if left is None or right is None:
            return
        while right.type in ("cast_expression", "parenthesized_expression"):
            inner = right.child_by_field_name("value") or (right.named_children[0] if right.named_children else None)
            if inner is None:
                return
            right = inner
        if right.type == "pointer_expression":
            right = right.child_by_field_name("argument") or right
        if right.type not in ("identifier", "qualified_identifier"):
            return
        base = ""
        if left.type == "field_expression":
            owner = self.masked_text(left.child_by_field_name("field"))
            argument = left.child_by_field_name("argument")
            base = self.masked_text(argument) if argument is not None and argument.type == "identifier" else ""
        elif left.type == "identifier":
            owner = self.masked_text(left)
        elif left.type == "subscript_expression":
            owner = self._base_name(left)
        else:
            return
        if owner:
            record = {"field": owner, "target": self.masked_text(right), "line": self.line(left)}
            if base:
                record["base"] = base
            self.fnptr_assigns.append(record)

    def _base_name(self, node: Node | None) -> str:
        while node is not None:
            if node.type == "identifier":
                return self.masked_text(node)
            if node.type == "field_expression":
                return self.masked_text(node.child_by_field_name("field"))
            node = node.child_by_field_name("argument") or (node.named_children[0] if node.named_children else None)
        return ""

    def _access(self, node: Node | None, mode: str, body: _Body) -> None:
        """Record an access to the variable at the base of an lvalue expression."""
        path: list[str] = []
        deref = False
        current = node
        while current is not None:
            kind = current.type
            if kind == "identifier":
                name = self.masked_text(current)
                if not body.is_local(name):
                    self._record_access(current, name, mode, ".".join(reversed(path)), deref, body)
                return
            if kind == "qualified_identifier":
                self._record_access(current, self.masked_text(current), mode, "", deref, body)
                return
            if kind == "field_expression":
                path.append(self.masked_text(current.child_by_field_name("field")))
                operator = current.child_by_field_name("operator")
                deref = deref or (operator is not None and operator.type == "->")
                current = current.child_by_field_name("argument")
            elif kind == "subscript_expression":
                index = current.child_by_field_name("index") or current.child_by_field_name("indices")
                self._expression(index, body)
                current = current.child_by_field_name("argument")
                if not path:
                    deref = True
            elif kind == "pointer_expression":
                operator = current.child_by_field_name("operator")
                if operator is not None and operator.type == "*":
                    deref = True
                current = current.child_by_field_name("argument")
            elif kind == "parenthesized_expression":
                current = current.named_children[0] if current.named_children else None
            elif kind == "cast_expression":
                current = current.child_by_field_name("value")
            else:
                self._expression(current, body)
                return

    def _record_access(self, node: Node, name: str, mode: str, path: str, deref: bool, body: _Body) -> None:
        line = self.line(node)
        critical = body.critical > 0
        key = (name, line, mode, path, critical)
        if key in body.seen:
            return
        body.seen.add(key)
        record = {"name": name, "line": line, "rw": mode}
        if path:
            record["path"] = path
        if deref:
            record["deref"] = True
        if critical:
            record["critical"] = True
        if body.superloop:
            record["loop"] = True
        if body.dead:
            record["dead"] = True
        body.accesses.append(record)

    def _call(self, node: Node, body: _Body) -> None:
        callee = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        if callee is None:
            return
        while callee.type == "parenthesized_expression" and callee.named_children:
            callee = callee.named_children[0]
        name, kind, receiver = "", "direct", ""
        if callee.type == "identifier":
            name = self.masked_text(callee)
            if body.is_local(name):
                kind = "indirect"
        elif callee.type in ("qualified_identifier", "template_function"):
            name = re.sub(r"<.*>", "", self.masked_text(callee)).replace(" ", "")
        elif callee.type == "field_expression":
            name = self.masked_text(callee.child_by_field_name("field"))
            name = re.sub(r"<.*>", "", name)
            kind = "member"
            receiver_node = callee.child_by_field_name("argument")
            receiver = _squash(self.masked_text(receiver_node), 60)
            self._expression(receiver_node, body)
        elif callee.type in ("pointer_expression", "subscript_expression"):
            name = self._base_name(callee)
            kind = "indirect"
            self._access(callee, "r", body)
        else:
            self._expression(callee, body)

        critical_before = body.critical
        if name:
            self._record_call(node, name, kind, receiver, arguments, body)
        if arguments is not None:
            first_is_target = name in _FIRST_ARG_WRITERS
            for index, argument in enumerate(arguments.named_children):
                if index == 0 and first_is_target:
                    target = argument
                    while target.type == "cast_expression":
                        target = target.child_by_field_name("value") or target
                    if target.type == "pointer_expression":
                        target = target.child_by_field_name("argument") or target
                    self._access(target, "w", body)
                else:
                    self._expression(argument, body)
        if name and kind == "direct":
            self._update_critical(name, arguments, body, critical_before)

    def _update_critical(self, name: str, arguments: Node | None, body: _Body, depth: int) -> None:
        if _MASK_REGISTER.match(name):
            text = self.masked_text(arguments).strip("() \t")
            if _FALSE_LITERAL.match(text):
                body.critical = 0
            elif re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|\d+)[uUlL]*", text) or depth == 0:
                body.critical = depth + 1
            else:
                body.critical = depth - 1
        elif _CRITICAL_EXIT.search(name):
            body.critical = max(0, depth - 1)
        elif _CRITICAL_ENTER.search(name):
            body.critical = depth + 1

    def _record_call(
        self, node: Node, name: str, kind: str, receiver: str, arguments: Node | None, body: _Body
    ) -> None:
        record: dict = {
            "name": name,
            "line": self.line(node),
            "end": self.end_line(node),
            "col": node.start_point[1] + 1,
            "kind": kind,
        }
        if receiver:
            record["recv"] = receiver
            if receiver_type := body.type_of(receiver):
                record["recv_type"] = receiver_type
        if arguments is not None:
            names = []
            for argument in arguments.named_children:
                if argument.type == "comment":
                    continue
                names.append(self._argument_symbol(argument))
            if any(names):
                record["args"] = names
        if body.guards:
            record["guards"] = [list(g) for g in body.guards]
        if body.critical > 0:
            record["critical"] = True
        if body.superloop:
            record["loop"] = True
        if body.dead:
            record["dead"] = True
        body.calls.append(record)

    def _argument_symbol(self, node: Node) -> str:
        """Bare identifier behind casts and address-of; used to spot callbacks passed by name."""
        while True:
            if node.type in ("identifier", "qualified_identifier"):
                return self.masked_text(node)
            if node.type == "cast_expression":
                inner = node.child_by_field_name("value")
            elif node.type == "pointer_expression":
                inner = node.child_by_field_name("argument")
            elif node.type == "parenthesized_expression" and node.named_children:
                inner = node.named_children[0]
            else:
                return ""
            if inner is None:
                return ""
            node = inner


def extract_c_family(text: str, language: str) -> dict:
    return CFamilyExtractor(text, language).extract()
