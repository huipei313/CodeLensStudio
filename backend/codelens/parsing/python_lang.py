"""Fact extraction for Python from tree-sitter syntax trees."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

import tree_sitter_python
from tree_sitter import Language, Node, Parser

_LANGUAGE = Language(tree_sitter_python.language())
_PARSER_LOCAL = threading.local()


def _parser() -> Parser:
    parser: Parser | None = getattr(_PARSER_LOCAL, "parser", None)
    if parser is None:
        parser = Parser(_LANGUAGE)
        _PARSER_LOCAL.parser = parser
    return parser
_FUNCTION_NODES = {"function_definition", "class_definition", "lambda"}


def _squash(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(slots=True)
class _Body:
    calls: list[dict] = field(default_factory=list)
    accesses: list[dict] = field(default_factory=list)
    seen: set[tuple] = field(default_factory=set)
    locals: set[str] = field(default_factory=set)
    types: dict[str, str] = field(default_factory=dict)
    guards: list[list] = field(default_factory=list)
    superloop: bool = False
    has_superloop: bool = False
    dead: bool = False
    module_level: bool = False


class PythonExtractor:
    def __init__(self, text: str):
        self.source = text.encode("utf-8", "replace")
        self.tree = _parser().parse(self.source)
        self.functions: list[dict] = []
        self.types: list[dict] = []
        self.globals: list[dict] = []
        self.includes: list[dict] = []
        self.scope: list[str] = []
        self.class_stack: list[dict] = []

    def text(self, node: Node | None) -> str:
        return "" if node is None else self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    @staticmethod
    def line(node: Node) -> int:
        return node.start_point[0] + 1

    @staticmethod
    def end_line(node: Node) -> int:
        row, column = node.end_point
        return row if column == 0 and row > node.start_point[0] else row + 1

    def extract(self) -> dict:
        root = self.tree.root_node
        module_body = _Body(module_level=True)
        self._collect_globals(root)
        main_guard: Node | None = None
        for child in root.named_children:
            if self._is_main_guard(child):
                main_guard = child
            else:
                self._statement(child, module_body)
        if module_body.calls:
            self._append_function(
                "<module>", "<module>", root, 1, max(1, self.end_line(root)), "模块级代码", module_body
            )
        if main_guard is not None:
            body = _Body(module_level=True)
            self._statement(main_guard.child_by_field_name("consequence"), body)
            self._append_function(
                "__main__", "__main__", main_guard, self.line(main_guard), self.end_line(main_guard),
                'if __name__ == "__main__":', body,
            )  # fmt: skip
        return {
            "functions": self.functions,
            "types": self.types,
            "macros": [],
            "globals": self.globals,
            "includes": self.includes,
            "toplevel_calls": [],
            "fnptr_assigns": [],
            "has_errors": root.has_error,
        }

    def _is_main_guard(self, node: Node) -> bool:
        if node.type != "if_statement":
            return False
        condition = self.text(node.child_by_field_name("condition"))
        return "__name__" in condition and "__main__" in condition

    def _append_function(
        self, name: str, qualname: str, node: Node, start: int, end: int, signature: str, body: _Body
    ) -> None:
        self.functions.append(
            {
                "name": name,
                "qualname": qualname,
                "cls": "",
                "start": start,
                "end": end,
                "body": start,
                "signature": signature,
                "params": [],
                "static": False,
                "weak": False,
                "isr": None,
                "doc": "",
                "calls": body.calls,
                "accesses": body.accesses,
                "superloop": body.has_superloop,
            }
        )

    # ---- module scope --------------------------------------------------------------------------

    def _collect_globals(self, root: Node) -> None:
        seen: set[str] = set()

        def add(target: Node, annotation: str, value: Node | None) -> None:
            if target.type == "identifier":
                name = self.text(target)
                if name in seen:
                    return
                seen.add(name)
                self.globals.append(
                    {
                        "name": name,
                        "type": annotation or self._literal_type(value),
                        "line": self.line(target),
                        "volatile": False,
                        "const": name.isupper(),
                        "static": False,
                        "extern": False,
                        "pointer": False,
                        "pointee_volatile": False,
                        "array": False,
                        "scope": "",
                    }
                )
            elif target.type in ("pattern_list", "tuple_pattern", "list_pattern"):
                for child in target.named_children:
                    add(child, "", None)

        def walk(node: Node) -> None:
            for child in node.named_children:
                if child.type == "expression_statement":
                    for inner in child.named_children:
                        while inner is not None and inner.type == "assignment":
                            value = inner.child_by_field_name("right")
                            add(inner.child_by_field_name("left"), self.text(inner.child_by_field_name("type")), value)
                            inner = value
                elif child.type in (
                    "if_statement", "else_clause", "elif_clause", "block", "try_statement", "except_clause", "with_statement",
                ):  # fmt: skip
                    walk(child)

        walk(root)

    def _literal_type(self, node: Node | None) -> str:
        if node is None:
            return ""
        return {
            "integer": "int", "float": "float", "string": "str", "true": "bool", "false": "bool",
            "list": "list", "dictionary": "dict", "set": "set", "tuple": "tuple", "none": "None",
        }.get(node.type, self._constructed_type(node))  # fmt: skip

    def _constructed_type(self, node: Node | None) -> str:
        """Class name when an expression looks like ``ClassName(...)``."""
        if node is None or node.type != "call":
            return ""
        name = self.text(node.child_by_field_name("function"))
        last = name.rpartition(".")[2]
        return name if last[:1].isupper() else ""

    # ---- definitions ---------------------------------------------------------------------------

    def _function(self, node: Node, decorators: list[str], outer: Node) -> None:
        name = self.text(node.child_by_field_name("name"))
        qualname = ".".join([*self.scope, name])
        body = _Body()
        params = []
        for param in (node.child_by_field_name("parameters") or node).named_children:
            name_node = param
            if param.type in ("default_parameter", "typed_default_parameter"):
                name_node = param.child_by_field_name("name")
            elif param.type in ("typed_parameter", "list_splat_pattern", "dictionary_splat_pattern"):
                name_node = param.named_children[0] if param.named_children else param
            if name_node is None or name_node.type not in (
                "identifier", "list_splat_pattern", "dictionary_splat_pattern",
            ):  # fmt: skip
                continue
            param_name = self.text(name_node).lstrip("*")
            param_type = self.text(param.child_by_field_name("type"))
            params.append({"name": param_name, "type": param_type})
            body.locals.add(param_name)
            if param_type:
                body.types[param_name] = param_type.strip("\"'")
        block = node.child_by_field_name("body")
        global_names: set[str] = set()
        self._collect_locals(block, body.locals, global_names)
        body.locals -= global_names
        owner = self.class_stack[-1] if self.class_stack else None

        self.scope.append(name)
        saved_classes, self.class_stack = self.class_stack, []
        self._statement(block, body, owner)
        self.class_stack = saved_classes
        self.scope.pop()

        signature_end = block.start_byte if block is not None else node.end_byte
        signature = self.source[node.start_byte : signature_end].decode("utf-8", "replace")
        self.functions.append(
            {
                "name": name,
                "qualname": qualname,
                "cls": owner["name"] if owner else "",
                "start": self.line(outer),
                "end": self.end_line(node),
                "body": self.line(block) if block is not None else self.line(node),
                "signature": _squash(signature, 240),
                "params": params,
                "static": False,
                "weak": False,
                "isr": None,
                "doc": self._docstring(block),
                "decorators": decorators,
                "calls": body.calls,
                "accesses": body.accesses,
                "superloop": body.has_superloop,
            }
        )

    def _docstring(self, block: Node | None) -> str:
        if block is None or not block.named_children:
            return ""
        first = block.named_children[0]
        if first.type == "expression_statement" and first.named_children and first.named_children[0].type == "string":
            text = self.text(first.named_children[0]).strip("rRbBuUfF")
            return "\n".join(line.strip() for line in text.strip("\"'").strip().splitlines())[:600]
        return ""

    def _class(self, node: Node, outer: Node) -> None:
        name = self.text(node.child_by_field_name("name"))
        bases = [
            self.text(c)
            for c in (node.child_by_field_name("superclasses") or node).named_children
            if c.type in ("identifier", "attribute") and node.child_by_field_name("superclasses") is not None
        ]
        record = {
            "name": ".".join([*self.scope, name]),
            "aliases": [],
            "kind": "class",
            "line": self.line(outer),
            "end": self.end_line(node),
            "fields": [],
            "bases": bases,
            "attrs": {},
        }
        self.types.append(record)
        self.scope.append(name)
        self.class_stack.append(record)
        class_body = _Body()
        for child in (node.child_by_field_name("body") or node).named_children:
            self._statement(child, class_body, record)
        self.class_stack.pop()
        self.scope.pop()

    def _collect_locals(self, node: Node | None, names: set[str], global_names: set[str]) -> None:
        if node is None:
            return
        for child in node.named_children:
            kind = child.type
            if kind in ("global_statement", "nonlocal_statement"):
                global_names.update(self.text(c) for c in child.named_children)
            elif kind in ("function_definition", "class_definition"):
                names.add(self.text(child.child_by_field_name("name")))
            elif kind == "decorated_definition":
                definition = child.child_by_field_name("definition")
                names.add(self.text(definition.child_by_field_name("name")))
            elif kind in ("import_statement", "import_from_statement"):
                continue
            else:
                if kind in ("assignment", "augmented_assignment", "for_statement", "for_in_clause"):
                    self._bind(child.child_by_field_name("left"), names)
                elif kind == "named_expression":
                    self._bind(child.child_by_field_name("name"), names)
                elif kind == "as_pattern_target" or kind == "lambda_parameters":
                    for target in child.named_children:
                        self._bind(target, names)
                self._collect_locals(child, names, global_names)

    def _bind(self, target: Node | None, names: set[str]) -> None:
        if target is None:
            return
        if target.type == "identifier":
            names.add(self.text(target))
        elif target.type in ("pattern_list", "tuple_pattern", "list_pattern", "list_splat_pattern"):
            for child in target.named_children:
                self._bind(child, names)

    # ---- statements ----------------------------------------------------------------------------

    def _guarded(self, node: Node | None, guard: list, body: _Body, owner: dict | None) -> None:
        if node is None:
            return
        body.guards.append(guard)
        self._statement(node, body, owner)
        body.guards.pop()

    def _statement(self, node: Node | None, body: _Body, owner: dict | None = None) -> None:
        if node is None:
            return
        kind = node.type
        if kind in ("block", "module"):
            outer_dead = body.dead
            for child in node.named_children:
                self._statement(child, body, owner)
                if child.type in ("return_statement", "raise_statement", "break_statement", "continue_statement"):
                    body.dead = True
            body.dead = outer_dead
        elif kind == "function_definition":
            self._function(node, [], node)
        elif kind == "class_definition":
            self._class(node, node)
        elif kind == "decorated_definition":
            decorators = [self.text(c).lstrip("@") for c in node.named_children if c.type == "decorator"]
            definition = node.child_by_field_name("definition")
            if definition.type == "class_definition":
                self._class(definition, node)
            else:
                self._function(definition, decorators, node)
        elif kind == "import_statement":
            for child in node.named_children:
                module = child.child_by_field_name("name") if child.type == "aliased_import" else child
                alias = self.text(child.child_by_field_name("alias")) if child.type == "aliased_import" else ""
                name = self.text(module)
                self.includes.append(
                    {"target": name, "system": False, "line": self.line(node), "names": {alias or name: ""}}
                )
        elif kind == "import_from_statement":
            module = self.text(node.child_by_field_name("module_name"))
            names = {}
            for child in node.children_by_field_name("name"):
                if child.type == "aliased_import":
                    names[self.text(child.child_by_field_name("alias"))] = self.text(child.child_by_field_name("name"))
                else:
                    names[self.text(child)] = self.text(child)
            if any(c.type == "wildcard_import" for c in node.named_children):
                names["*"] = "*"
            self.includes.append(
                {"target": module, "system": False, "line": self.line(node), "names": names, "from": True}
            )
        elif kind == "if_statement":
            condition = node.child_by_field_name("condition")
            self._expression(condition, body, owner)
            text = _squash(self.text(condition), 120)
            self._guarded(node.child_by_field_name("consequence"), ["if", text, self.line(node)], body, owner)
            for clause in node.children_by_field_name("alternative"):
                if clause.type == "elif_clause":
                    inner = clause.child_by_field_name("condition")
                    self._expression(inner, body, owner)
                    guard = ["elif", _squash(self.text(inner), 120), self.line(clause)]
                    self._guarded(clause.child_by_field_name("consequence"), guard, body, owner)
                else:
                    guard = ["else", text, self.line(clause)]
                    self._guarded(clause.child_by_field_name("body"), guard, body, owner)
        elif kind == "while_statement":
            condition = node.child_by_field_name("condition")
            self._expression(condition, body, owner)
            text = _squash(self.text(condition), 120)
            endless = text in ("True", "1")
            outer = body.superloop
            if endless:
                body.superloop = body.has_superloop = True
            guard = ["loop", "", self.line(node)] if endless else ["while", text, self.line(node)]
            self._guarded(node.child_by_field_name("body"), guard, body, owner)
            body.superloop = outer
        elif kind == "for_statement":
            right = node.child_by_field_name("right")
            self._expression(right, body, owner)
            text = _squash(f"{self.text(node.child_by_field_name('left'))} in {self.text(right)}", 120)
            self._guarded(node.child_by_field_name("body"), ["for", text, self.line(node)], body, owner)
        elif kind == "try_statement":
            self._statement(node.child_by_field_name("body"), body, owner)
            for clause in node.named_children:
                if clause.type in ("except_clause", "except_group_clause"):
                    header = _squash(self.text(clause).split(":", 1)[0].removeprefix("except").strip(), 80)
                    block = next((c for c in clause.named_children if c.type == "block"), None)
                    self._guarded(block, ["except", header, self.line(clause)], body, owner)
                elif clause.type in ("finally_clause", "else_clause"):
                    self._statement(next((c for c in clause.named_children if c.type == "block"), None), body, owner)
        elif kind == "with_statement":
            for child in node.named_children:
                if child.type == "block":
                    self._statement(child, body, owner)
                else:
                    self._expression(child, body, owner)
        elif kind == "match_statement":
            subject = node.child_by_field_name("subject")
            self._expression(subject, body, owner)
            for clause in (node.child_by_field_name("body") or node).named_children:
                if clause.type == "case_clause":
                    pattern = _squash(self.text(clause).split(":", 1)[0].removeprefix("case").strip(), 80)
                    block = clause.child_by_field_name("consequence")
                    self._guarded(block, ["case", pattern, self.line(clause)], body, owner)
        elif kind in ("comment", "global_statement", "nonlocal_statement", "pass_statement"):
            return
        else:
            for child in node.named_children:
                self._expression(child, body, owner)

    # ---- expressions ---------------------------------------------------------------------------

    def _expression(self, node: Node | None, body: _Body, owner: dict | None) -> None:
        if node is None:
            return
        kind = node.type
        if kind == "identifier":
            self._access(node, "r", body)
        elif kind == "assignment":
            value = node.child_by_field_name("right")
            self._expression(value, body, owner)
            left = node.child_by_field_name("left")
            self._target(left, "w", body, owner)
            self._remember_type(left, value, body, owner)
        elif kind == "augmented_assignment":
            self._expression(node.child_by_field_name("right"), body, owner)
            self._target(node.child_by_field_name("left"), "rw", body, owner)
        elif kind == "call":
            self._call(node, body, owner)
        elif kind == "attribute":
            base = node.child_by_field_name("object")
            if base is not None and base.type == "identifier":
                self._access(base, "r", body, self.text(node.child_by_field_name("attribute")))
            else:
                self._expression(base, body, owner)
        elif kind == "keyword_argument":
            self._expression(node.child_by_field_name("value"), body, owner)
        elif kind == "lambda":
            self._expression(node.child_by_field_name("body"), body, owner)
        elif kind in ("string", "comment", "type"):
            for child in node.named_children:
                if child.type == "interpolation":
                    self._expression(child, body, owner)
        else:
            for child in node.named_children:
                self._expression(child, body, owner)

    def _remember_type(self, left: Node | None, value: Node | None, body: _Body, owner: dict | None) -> None:
        constructed = self._constructed_type(value)
        if left is None or not constructed:
            return
        if left.type == "identifier":
            body.types[self.text(left)] = constructed
        elif (
            left.type == "attribute"
            and owner is not None
            and "attrs" in owner
            and self.text(left.child_by_field_name("object")) == "self"
        ):
            owner["attrs"][self.text(left.child_by_field_name("attribute"))] = constructed

    def _target(self, node: Node | None, mode: str, body: _Body, owner: dict | None) -> None:
        if node is None:
            return
        if node.type == "identifier":
            self._access(node, mode, body)
        elif node.type == "attribute":
            base = node.child_by_field_name("object")
            if base is not None and base.type == "identifier":
                self._access(base, mode, body, self.text(node.child_by_field_name("attribute")))
            else:
                self._expression(base, body, owner)
        elif node.type == "subscript":
            self._expression(node.child_by_field_name("subscript"), body, owner)
            self._target(node.child_by_field_name("value"), mode, body, owner)
        else:
            for child in node.named_children:
                self._target(child, mode, body, owner)

    def _access(self, node: Node, mode: str, body: _Body, path: str = "") -> None:
        name = self.text(node)
        if name in ("self", "cls") or name in body.locals:
            return
        key = (name, self.line(node), mode, path)
        if key in body.seen:
            return
        body.seen.add(key)
        record = {"name": name, "line": self.line(node), "rw": mode}
        if path:
            record["path"] = path
        if body.superloop:
            record["loop"] = True
        body.accesses.append(record)

    def _call(self, node: Node, body: _Body, owner: dict | None) -> None:
        callee = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        name, kind, receiver = "", "direct", ""
        if callee is not None and callee.type == "identifier":
            name = self.text(callee)
        elif callee is not None and callee.type == "attribute":
            name = self.text(callee.child_by_field_name("attribute"))
            kind = "member"
            base = callee.child_by_field_name("object")
            receiver = _squash(self.text(base), 60)
            if base is not None and base.type != "identifier":
                self._expression(base, body, owner)
            elif base is not None:
                self._access(base, "r", body)
        else:
            self._expression(callee, body, owner)
        if name:
            record: dict = {
                "name": name,
                "line": self.line(node),
                "end": self.end_line(node),
                "col": node.start_point[1] + 1,
                "kind": kind,
            }
            if receiver:
                record["recv"] = receiver
                if receiver in body.types:
                    record["recv_type"] = body.types[receiver]
            if arguments is not None:
                names = []
                for argument in arguments.named_children:
                    label = ""
                    if argument.type == "keyword_argument":
                        label = self.text(argument.child_by_field_name("name")) + "="
                        argument = argument.child_by_field_name("value")
                    symbol = self.text(argument) if argument.type in ("identifier", "attribute") else ""
                    names.append(label + symbol if symbol else "")
                if any(names):
                    record["args"] = names
            if body.guards:
                record["guards"] = [list(g) for g in body.guards]
            if body.superloop:
                record["loop"] = True
            if body.dead:
                record["dead"] = True
            body.calls.append(record)
        if arguments is not None:
            for argument in arguments.named_children:
                self._expression(argument, body, owner)


def extract_python(text: str) -> dict:
    return PythonExtractor(text).extract()
