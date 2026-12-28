"""Fact extraction for Java from tree-sitter syntax trees."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

import tree_sitter_java
from tree_sitter import Language, Node, Parser

_LANGUAGE = Language(tree_sitter_java.language())
_PARSER_LOCAL = threading.local()


def _parser() -> Parser:
    parser: Parser | None = getattr(_PARSER_LOCAL, "parser", None)
    if parser is None:
        parser = Parser(_LANGUAGE)
        _PARSER_LOCAL.parser = parser
    return parser
_TYPE_NODES = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
}
_GENERIC_RE = re.compile(r"<.*>")
_LOWER_IDENT = re.compile(r"\b[A-Za-z_]*[a-z][A-Za-z0-9_]*\b")
_ZERO_EXIT_COND = re.compile(
    r"^\(*\s*(?:!\s*([A-Za-z_][\w.]+)|([A-Za-z_][\w.]+)\s*(?:==|<=)\s*0[lLfFdD.]*|0[lLfFdD.]*\s*(?:==|>=)\s*([A-Za-z_][\w.]+))\s*\)*$"
)
_TRUE_LITERAL = re.compile(r"^\(*\s*true\s*\)*$")
_JUMPS = {"return_statement", "break_statement", "continue_statement", "throw_statement"}


def _squash(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _simple_type(raw: str) -> str:
    cleaned = _GENERIC_RE.sub("", raw).strip()
    cleaned = cleaned.replace("[]", "").strip()
    return cleaned.rpartition(".")[2].strip()


@dataclass(slots=True)
class _Body:
    calls: list[dict] = field(default_factory=list)
    accesses: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    seen: set[tuple] = field(default_factory=set)
    scopes: list[dict[str, str]] = field(default_factory=list)
    guards: list[list] = field(default_factory=list)
    zero_checked: set[str] = field(default_factory=set)
    dead: bool = False
    superloop: bool = False
    has_superloop: bool = False

    def type_of(self, name: str) -> str:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return ""


class JavaExtractor:
    def __init__(self, text: str):
        self.source = text.encode("utf-8", "replace")
        self.tree = _parser().parse(self.source)
        self.package = ""
        self.includes: list[dict] = []
        self.types: list[dict] = []
        self.globals: list[dict] = []
        self.functions: list[dict] = []
        self.class_stack: list[dict] = []

    def text(self, node: Node | None) -> str:
        if node is None:
            return ""
        return self.source[node.start_byte : node.end_byte].decode("utf-8", "replace")

    @staticmethod
    def line(node: Node) -> int:
        return node.start_point[0] + 1

    @staticmethod
    def end_line(node: Node) -> int:
        row, column = node.end_point
        return row if column == 0 and row > node.start_point[0] else row + 1

    def extract(self) -> dict:
        root = self.tree.root_node
        for child in root.named_children:
            if child.type == "package_declaration":
                for part in child.named_children:
                    if part.type in ("scoped_identifier", "identifier"):
                        self.package = self.text(part).strip()
            elif child.type == "import_declaration":
                self._import(child)
            elif child.type in _TYPE_NODES:
                self._type(child)
        return {
            "package": self.package,
            "functions": self.functions,
            "types": self.types,
            "macros": [],
            "globals": self.globals,
            "includes": self.includes,
            "toplevel_calls": [],
            "fnptr_assigns": [],
            "has_errors": root.has_error,
        }

    def _import(self, node: Node) -> None:
        raw = self.text(node)
        is_static = bool(re.search(r"\bstatic\b", raw))
        wildcard = any(child.type == "asterisk" for child in node.named_children)
        target = ""
        for child in node.named_children:
            if child.type in ("scoped_identifier", "identifier"):
                target = self.text(child).strip()
                break
        if not target:
            return
        if wildcard:
            target = f"{target}.*"
        self.includes.append(
            {
                "target": target,
                "system": False,
                "line": self.line(node),
                "wildcard": wildcard,
                "static": is_static,
            }
        )

    def _modifiers_and_annotations(self, node: Node) -> tuple[set[str], list[str]]:
        mods: set[str] = set()
        annotations: list[str] = []
        for child in node.children:
            if child.type != "modifiers":
                continue
            for item in child.children:
                if item.type in ("marker_annotation", "annotation"):
                    ann_text = self.text(item).strip().lstrip("@")
                    annotations.append(_squash(ann_text, 120))
                else:
                    word = self.text(item).strip()
                    if word:
                        mods.add(word)
        return mods, annotations

    def _type(self, node: Node) -> None:
        name_node = node.child_by_field_name("name")
        name = self.text(name_node).strip()
        if not name:
            return
        bases: list[str] = []
        for field_name in ("superclass", "interfaces"):
            part = node.child_by_field_name(field_name)
            if part is None:
                continue
            bases.extend(self._collect_type_names(part))
        record = {
            "name": name,
            "kind": _TYPE_NODES[node.type],
            "line": self.line(node),
            "end": self.end_line(node),
            "bases": list(dict.fromkeys(bases)),
            "attrs": {},
            "package": self.package,
        }
        self.types.append(record)
        body = node.child_by_field_name("body")
        if body is None:
            return
        self.class_stack.append(record)
        # First pass collects fields so method bodies know field types regardless of declaration order.
        for member in body.named_children:
            if member.type == "field_declaration":
                self._field(member, record)
        for member in body.named_children:
            if member.type in ("method_declaration", "constructor_declaration"):
                self._method(member, record)
            elif member.type in _TYPE_NODES:
                self._type(member)
        self.class_stack.pop()

    def _collect_type_names(self, node: Node) -> list[str]:
        found: list[str] = []
        for child in node.named_children:
            if child.type in ("type_identifier", "scoped_type_identifier"):
                simple = _simple_type(self.text(child))
                if simple:
                    found.append(simple)
            elif child.type == "generic_type":
                base = child.named_children[0] if child.named_children else None
                simple = _simple_type(self.text(base)) if base is not None else ""
                if simple:
                    found.append(simple)
            elif child.type == "type_list":
                found.extend(self._collect_type_names(child))
        return found

    def _field(self, node: Node, owner: dict) -> None:
        mods, _ = self._modifiers_and_annotations(node)
        type_node = node.child_by_field_name("type")
        type_text = _simple_type(self.text(type_node))
        for decl in node.children_by_field_name("declarator"):
            field_name = self.text(decl.child_by_field_name("name")).strip()
            if not field_name:
                continue
            if type_text:
                owner["attrs"][field_name] = type_text
            if "static" in mods:
                self.globals.append(
                    {
                        "name": f"{owner['name']}.{field_name}",
                        "type": _squash(self.text(type_node), 80),
                        "line": self.line(decl),
                        "volatile": "volatile" in mods,
                        "const": "final" in mods,
                        "static": True,
                        "extern": False,
                        "pointer": False,
                        "pointee_volatile": False,
                        "array": "[]" in self.text(type_node),
                        "scope": owner["name"],
                    }
                )

    def _leading_comment(self, node: Node) -> str:
        parts = []
        previous = node.prev_named_sibling
        next_line = node.start_point[0]
        while previous is not None and previous.type in ("block_comment", "line_comment") and next_line - previous.end_point[0] <= 1:
            parts.append(self.text(previous))
            next_line = previous.start_point[0]
            previous = previous.prev_named_sibling
        text = "\n".join(reversed(parts))
        lines = [re.sub(r"^\s*(?:/\*+!?<?|\*+/|//+!?<?|\*)\s?|\s*\*+/\s*$", "", raw) for raw in text.split("\n")]
        return "\n".join(line.rstrip() for line in lines if line.strip(" *-=/"))[:600]

    def _method(self, node: Node, owner: dict) -> None:
        name_node = node.child_by_field_name("name")
        name = self.text(name_node).strip()
        body_node = node.child_by_field_name("body")
        if not name or body_node is None:
            return
        mods, annotations = self._modifiers_and_annotations(node)
        params: list[dict] = []
        body = _Body(scopes=[dict(owner["attrs"])])
        param_list = node.child_by_field_name("parameters")
        if param_list is not None:
            for param in param_list.named_children:
                if param.type not in ("formal_parameter", "spread_parameter"):
                    continue
                p_type = self.text(param.child_by_field_name("type"))
                p_name = self.text(param.child_by_field_name("name")).strip()
                if not p_name and param.type == "spread_parameter":
                    decl = next((c for c in param.named_children if c.type == "variable_declarator"), None)
                    p_name = self.text(decl.child_by_field_name("name")).strip() if decl else ""
                if p_name:
                    simple = _simple_type(p_type)
                    if simple:
                        body.scopes[0][p_name] = simple
                    params.append({"name": p_name, "type": _squash(p_type, 80)})

        self._statement(body_node, body)
        sig_bytes = self.source[node.start_byte : body_node.start_byte].decode("utf-8", "replace")
        # Keep the last line of the signature if annotations preceded it.
        sig_lines = [line.strip() for line in sig_bytes.splitlines() if line.strip() and not line.strip().startswith("@")]
        signature = _squash(" ".join(sig_lines) or sig_bytes, 240)
        self.functions.append(
            {
                "name": name,
                "qualname": f"{owner['name']}.{name}",
                "cls": owner["name"],
                "start": self.line(node),
                "end": self.end_line(node),
                "body": self.line(body_node),
                "signature": signature,
                "params": params,
                "static": "static" in mods,
                "weak": False,
                "isr": None,
                "doc": self._leading_comment(node),
                "decorators": annotations,
                "calls": body.calls,
                "accesses": body.accesses,
                "checks": body.checks,
                "superloop": body.has_superloop,
            }
        )

    # ---- statements ----------------------------------------------------------------------------

    def _block(self, children: list[Node], body: _Body) -> None:
        outer_dead = body.dead
        saved_checked = set(body.zero_checked)
        for child in children:
            self._statement(child, body)
            if child.type in _JUMPS:
                body.dead = True
        body.dead = outer_dead
        body.zero_checked = saved_checked

    def _branch(self, node: Node | None, guard: list, body: _Body) -> None:
        if node is None:
            return
        body.guards.append(guard)
        self._statement(node, body)
        body.guards.pop()

    @staticmethod
    def _always_exits(node: Node) -> bool:
        if node.type in _JUMPS:
            return True
        if node.type == "block":
            last = next(
                (c for c in reversed(node.named_children) if c.type not in ("line_comment", "block_comment")),
                None,
            )
            return last is not None and last.type in _JUMPS
        return False

    @staticmethod
    def _zero_guard_target(cond_text: str) -> str | None:
        match = _ZERO_EXIT_COND.match(cond_text.strip())
        if not match:
            return None
        ident = match.group(1) or match.group(2) or match.group(3)
        return re.sub(r"\s+", "", ident) if ident else None

    def _statement(self, node: Node | None, body: _Body) -> None:
        if node is None:
            return
        kind = node.type
        if kind in ("block", "constructor_body"):
            body.scopes.append({})
            self._block(node.named_children, body)
            body.scopes.pop()
        elif kind == "local_variable_declaration":
            t_node = node.child_by_field_name("type")
            simple = _simple_type(self.text(t_node))
            for decl in node.children_by_field_name("declarator"):
                v_name = self.text(decl.child_by_field_name("name")).strip()
                val = decl.child_by_field_name("value")
                if val is not None:
                    self._expression(val, body)
                if v_name and simple and simple != "var":
                    body.scopes[-1][v_name] = simple
                elif v_name and val is not None and val.type == "object_creation_expression":
                    created = _simple_type(self.text(val.child_by_field_name("type")))
                    if created:
                        body.scopes[-1][v_name] = created
        elif kind == "if_statement":
            cond = node.child_by_field_name("condition")
            self._expression(cond, body)
            text = _squash(self.text(cond).strip()[1:-1] if cond else "", 120)
            cons = node.child_by_field_name("consequence")
            alt = node.child_by_field_name("alternative")
            self._branch(cons, ["if", text, self.line(node)], body)
            if alt is not None:
                self._branch(alt, ["else", text, self.line(node)], body)
            elif cons is not None and self._always_exits(cons) and (zero_var := self._zero_guard_target(text)):
                body.zero_checked.add(zero_var)
        elif kind == "while_statement":
            cond = node.child_by_field_name("condition")
            self._expression(cond, body)
            endless = cond is not None and bool(_TRUE_LITERAL.match(self.text(cond).strip()))
            guard = ["loop", "", self.line(node)] if endless else ["while", _squash(self.text(cond).strip()[1:-1], 120), self.line(node)]
            outer = body.superloop
            if endless:
                body.superloop = True
                body.has_superloop = True
            self._branch(node.child_by_field_name("body"), guard, body)
            body.superloop = outer
        elif kind in ("for_statement", "enhanced_for_statement"):
            body.scopes.append({})
            for child in node.named_children:
                if child.type == "block":
                    self._statement(child, body)
                else:
                    self._expression(child, body)
            body.scopes.pop()
        elif kind == "switch_expression":
            cond = node.child_by_field_name("condition")
            self._expression(cond, body)
            switch_text = _squash(self.text(cond).strip()[1:-1] if cond else "", 60)
            switch_body = node.child_by_field_name("body")
            if switch_body is not None:
                self._check_switch_default(self.line(node), switch_text, switch_body, body)
                self._statement(switch_body, body)
        elif kind == "switch_block":
            for child in node.named_children:
                self._statement(child, body)
        elif kind in ("switch_block_statement_group", "switch_rule"):
            for child in node.named_children:
                if child.type != "switch_label":
                    self._statement(child, body)
        elif kind == "try_statement":
            for child in node.named_children:
                if child.type == "catch_clause":
                    self._catch(child, body)
                elif child.type == "finally_clause":
                    self._statement(child.named_children[0] if child.named_children else None, body)
                else:
                    self._statement(child, body)
        elif kind == "catch_clause":
            self._catch(node, body)
        elif kind in ("expression_statement", "return_statement", "throw_statement", "assert_statement"):
            for child in node.named_children:
                self._expression(child, body)
        elif kind in ("line_comment", "block_comment"):
            return
        else:
            for child in node.named_children:
                self._statement(child, body) if child.type.endswith(("_statement", "_clause")) or child.type == "block" else self._expression(child, body)

    def _catch(self, node: Node, body: _Body) -> None:
        catch_body = node.child_by_field_name("body")
        if catch_body is None:
            return
        executable = [c for c in catch_body.named_children if c.type not in ("line_comment", "block_comment")]
        if not executable and not body.dead:
            body.checks.append({"kind": "empty_catch", "line": self.line(node)})
        self._statement(catch_body, body)

    # ---- expressions ---------------------------------------------------------------------------

    def _expression(self, node: Node | None, body: _Body) -> None:
        if node is None:
            return
        kind = node.type
        if kind == "method_invocation":
            self._call(node, body)
        elif kind == "object_creation_expression":
            type_node = node.child_by_field_name("type")
            created = _simple_type(self.text(type_node))
            if created:
                self._record_call(node, created, "new", "", created, body)
            self._expression(node.child_by_field_name("arguments"), body)
        elif kind == "assignment_expression":
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            op = node.child_by_field_name("operator")
            self._expression(right, body)
            if op is not None and op.type in ("/=", "%="):
                self._check_division(self.line(node), op.type, right, body)
        elif kind == "binary_expression":
            op = node.child_by_field_name("operator")
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            op_text = op.type if op is not None else ""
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
        elif kind == "ternary_expression":
            cond = node.child_by_field_name("condition")
            cons = node.child_by_field_name("consequence")
            alt = node.child_by_field_name("alternative")
            cond_text = _squash(self.text(cond), 120) if cond else ""
            self._expression(cond, body)
            body.guards.append(["if", cond_text, self.line(node)])
            self._expression(cons, body)
            body.guards.pop()
            body.guards.append(["else", cond_text, self.line(node)])
            self._expression(alt, body)
            body.guards.pop()
        elif kind in ("line_comment", "block_comment", "string_literal", "character_literal"):
            return
        else:
            for child in node.named_children:
                self._expression(child, body)

    def _call(self, node: Node, body: _Body) -> None:
        name_node = node.child_by_field_name("name")
        obj_node = node.child_by_field_name("object")
        args_node = node.child_by_field_name("arguments")
        name = self.text(name_node).strip()
        if not name:
            return
        if obj_node is None:
            self._record_call(node, name, "direct", "", "", body)
        else:
            self._expression(obj_node, body)
            recv = self.text(obj_node).strip()
            recv_type = ""
            if obj_node.type == "object_creation_expression":
                recv_type = _simple_type(self.text(obj_node.child_by_field_name("type")))
            elif recv == "this":
                recv_type = self.class_stack[-1]["name"] if self.class_stack else ""
            elif recv.startswith("this."):
                attr = recv.removeprefix("this.").partition(".")[0]
                recv_type = self.class_stack[-1]["attrs"].get(attr, "") if self.class_stack else ""
            elif recv != "super":
                first = recv.partition(".")[0]
                recv_type = body.type_of(first)
                if not recv_type and first[:1].isupper():
                    recv_type = first
            self._record_call(node, name, "member", recv, recv_type, body)
        if args_node is not None:
            self._expression(args_node, body)

    def _record_call(
        self, node: Node, name: str, kind: str, recv: str, recv_type: str, body: _Body
    ) -> None:
        body.calls.append(
            {
                "name": name,
                "kind": kind,
                "recv": recv,
                "recv_type": recv_type,
                "line": self.line(node),
                "col": node.start_point[1] + 1,
                "end": self.end_line(node),
                "guards": [list(g) for g in body.guards],
                "critical": False,
                "dead": body.dead,
            }
        )

    # ---- checks --------------------------------------------------------------------------------

    def _check_switch_default(self, line: int, cond_text: str, switch_body: Node, body: _Body) -> None:
        if body.dead:
            return
        explicit_cases = 0
        has_default = False
        for child in switch_body.named_children:
            if child.type not in ("switch_block_statement_group", "switch_rule"):
                continue
            for item in child.named_children:
                if item.type == "switch_label":
                    label_text = self.text(item).strip()
                    if label_text.startswith("default"):
                        has_default = True
                    else:
                        explicit_cases += 1
        if explicit_cases >= 2 and not has_default:
            body.checks.append(
                {"kind": "switch_no_default", "line": line, "expr": cond_text, "cases": explicit_cases}
            )

    def _is_divisor_guarded(self, divisor_compact: str, body: _Body) -> bool:
        if divisor_compact in body.zero_checked:
            return True
        esc = re.escape(divisor_compact)
        for kind, guard_text, _ in body.guards:
            compact = re.sub(r"\s+", "", guard_text)
            if divisor_compact not in compact:
                continue
            if kind in ("if", "while") and re.search(
                rf"(?:^|[&(]){esc}(?:!=0|>0|>=1|&&|$|\))|(?:0!=|0<){esc}|Math\.abs\({esc}\)",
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
            inner = node.child_by_field_name("value") or (node.named_children[-1] if node.named_children else None)
            if inner is None:
                return
            node = inner
        if node.type in ("decimal_integer_literal", "decimal_floating_point_literal", "hex_integer_literal", "character_literal"):
            return
        raw = self.text(node)
        if not _LOWER_IDENT.search(raw):
            return
        compact = re.sub(r"\s+", "", raw)
        if not compact or self._is_divisor_guarded(compact, body):
            return
        body.checks.append({"kind": "division", "line": line, "op": op, "divisor": _squash(raw, 60)})


def extract_java(text: str) -> dict:
    return JavaExtractor(text).extract()
