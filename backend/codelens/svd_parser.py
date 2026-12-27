"""Expand CMSIS-SVD definitions into register offsets and bit ranges."""

from __future__ import annotations

import re
from collections.abc import Iterator
from xml.etree.ElementTree import Element, ParseError, SubElement, TreeBuilder, XMLParser, fromstring

from .errors import CodeLensError

MAX_BYTES = 32 * 1024 * 1024
_NUMBER = re.compile(r"(0x[0-9a-f]+|0b[01]+|#[01]+|[0-9]+)([kmgt]?)", re.IGNORECASE)
_CHILDREN = {"peripheral", "register", "cluster", "field", "enumeratedValues"}
_POSITION = {"bitRange", "bitOffset", "bitWidth", "lsb", "msb"}


class _SvdTree(TreeBuilder):
    def doctype(self, name, pubid, system):
        raise CodeLensError("SVD 文件不能包含 DTD 或外部实体。")


def _text(node: Element, key: str, default: str = "") -> str:
    return (node.findtext(key) or default).strip()


def _number(text: str) -> int:
    match = _NUMBER.fullmatch(text)
    if not match or len(text) > 300:
        raise CodeLensError(f"SVD 中的数字无效：{text[:40] or '缺少数值'}。")
    raw, scale = match.groups()
    raw = raw.lower().replace("#", "0b")
    value = int(raw, 0 if raw.startswith(("0x", "0b")) else 10)
    return value << (("kmgt".index(scale.lower()) + 1) * 10) if scale else value


def _hex(number: int) -> str:
    return f"0x{number:X}"


def _dimensions(node: Element) -> Iterator[tuple[str, int]]:
    name = _text(node, "name")
    if not name:
        raise CodeLensError(f"SVD 中的 {node.tag} 缺少名称。")
    if node.find("dim") is None:
        yield name, 0
        return
    count = _number(_text(node, "dim"))
    if not 1 <= count <= 65536:
        raise CodeLensError("SVD 数组维度超出范围。")
    step = _number(_text(node, "dimIncrement"))
    indices = _text(node, "dimIndex")
    if not indices:
        labels = map(str, range(count))
    elif match := re.fullmatch(r"(\d+|[a-zA-Z])\s*-\s*(\d+|[a-zA-Z])", indices):
        start, end = match.groups()
        as_number = int if start.isdigit() else ord
        a, b = as_number(start), as_number(end)
        if abs(a - b) + 1 != count:
            raise CodeLensError("SVD 数组下标与维度不一致。")
        direction = 1 if b >= a else -1
        labels = map(str if start.isdigit() else chr, range(a, b + direction, direction))
    else:
        parts = [s.strip() for s in indices.split(",")]
        if len(parts) != count:
            raise CodeLensError("SVD 数组下标与维度不一致。")
        labels = iter(parts)
    for index, label in enumerate(labels):
        yield name.replace("%s", label) if "%s" in name else f"{name}[{label}]", step * index


def _merge(base: Element, child: Element) -> Element:
    merged = Element(child.tag, child.attrib)
    overrides = {item.tag for item in child}
    if overrides & _POSITION:
        if "bitOffset" in overrides and "bitWidth" not in overrides:
            SubElement(merged, "bitWidth").text = str(_position(base)[1])
        overrides.update(_POSITION)
    members = {(item.tag, _text(item, "name")) for item in child if item.tag in _CHILDREN}
    for item in base:
        if item.tag in _CHILDREN and item.tag != "enumeratedValues":
            if (item.tag, _text(item, "name")) not in members:
                merged.append(item)
        elif item.tag not in overrides:
            merged.append(item)
    for item in child:
        parent = base.find(item.tag) if item.tag in ("fields", "registers") else None
        merged.append(_merge(parent, item) if parent is not None else item)
    return merged


def _properties(node: Element, parent: dict) -> dict:
    props = dict(parent)
    for key in ("size", "access", "resetValue", "resetMask", "modifiedWriteValues", "readAction"):
        if value := _text(node, key):
            props[key] = value
    return props


def _position(field: Element) -> tuple[int, int]:
    if bits := _text(field, "bitRange"):
        match = re.fullmatch(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", bits)
        if not match:
            raise CodeLensError(f"位域 {_text(field, 'name')} 的 bitRange 无效。")
        high, low = map(int, match.groups())
        return low, high - low + 1
    if field.find("lsb") is not None:
        low = _number(_text(field, "lsb"))
        return low, _number(_text(field, "msb")) - low + 1
    return _number(_text(field, "bitOffset")), _number(_text(field, "bitWidth", "1"))


class _Device:
    def __init__(self, root: Element):
        self.root = root
        self.scope: dict[Element, tuple[str, ...]] = {}
        self.symbols: dict[tuple[str, tuple[str, ...]], Element] = {}
        self.resolved: dict[Element, Element] = {}
        self.remaining = 96 * 1024 * 1024
        self._index(root, ())

    def _index(self, node: Element, path: tuple[str, ...]) -> None:
        if node.tag in _CHILDREN:
            self.scope[node] = path
            name = _text(node, "name")
            if name:
                path = (*path, name)
                self.symbols[node.tag, path] = node
        for child in node:
            if child.tag in _CHILDREN or child.tag in {"registers", "fields", "peripherals"}:
                self._index(child, path)

    def resolve(self, node: Element, seen: tuple[Element, ...] = ()) -> Element:
        ref = node.get("derivedFrom")
        if not ref:
            return node
        if node in seen or len(seen) >= 64:
            raise CodeLensError("SVD 的 derivedFrom 存在循环或继承过深。")
        if node not in self.resolved:
            scope = self.scope[node]
            parts = tuple(ref.split("."))
            for n in range(len(scope), -1, -1):
                base = self.symbols.get((node.tag, scope[:n] + parts))
                if base is not None:
                    self.resolved[node] = _merge(self.resolve(base, (*seen, node)), node)
                    break
            else:
                raise CodeLensError(f"SVD 找不到继承来源 {ref[:100]}。")
        return self.resolved[node]

    def _consume(self, node: Element, name: str) -> None:
        # A short dim declaration can duplicate an entire long description thousands of times.
        self.remaining -= 256 + len(name) + len(node.findtext("description") or "")
        if self.remaining < 0:
            raise CodeLensError("SVD 数组与继承展开后的数据量过大。")

    def _enums(self, field: Element) -> list[dict]:
        values = []
        for raw in field.findall("enumeratedValues"):
            group = self.resolve(raw)
            for item in group.findall("enumeratedValue"):
                self._consume(item, _text(item, "name"))
                value = _text(item, "value")
                default = _text(item, "isDefault") in ("1", "true")
                mask = None
                if not default and re.fullmatch(r"(?:#|0[bB])[01xX]+", value):
                    binary = value.lower().removeprefix("#").removeprefix("0b")
                    if "x" in binary:
                        mask = _hex(_number("#" + "".join("0" if bit == "x" else "1" for bit in binary)))
                        value = "#" + binary.replace("x", "0")
                values.append(
                    {
                        "name": _text(item, "name"),
                        "description": _text(item, "description"),
                        "value": None if default else _hex(_number(value)),
                        "mask": mask,
                        "usage": _text(group, "usage", "read-write"),
                    }
                )
        return values

    def fields(self, register: Element, props: dict, size: int) -> list[dict]:
        fields = []
        for raw in register.findall("fields/field"):
            field = self.resolve(raw)
            config = _properties(field, props)
            start, width = _position(field)
            for name, shift in _dimensions(field):
                self._consume(field, name)
                low = start + shift
                if width < 1 or low + width > size:
                    raise CodeLensError(f"位域 {name} 的位置超出 {size} 位寄存器。")
                fields.append(
                    {
                        "name": name,
                        "offset": low,
                        "width": width,
                        "description": _text(field, "description"),
                        "access": config["access"],
                        "modified": config.get("modifiedWriteValues", ""),
                        "readAction": config.get("readAction", ""),
                        "enums": self._enums(field),
                    }
                )
        return sorted(fields, key=lambda item: -item["offset"])

    def registers(self, parent: Element, defaults: dict, prefix: str = "", origin: int = 0) -> Iterator[dict]:
        for raw in parent:
            if raw.tag not in ("register", "cluster"):
                continue
            node = self.resolve(raw)
            props = _properties(node, defaults)
            address = origin + _number(_text(node, "addressOffset"))
            for name, shift in _dimensions(node):
                self._consume(node, prefix + name)
                offset = address + shift
                if node.tag == "cluster":
                    yield from self.registers(node, props, f"{prefix}{name}.", offset)
                    continue
                size = _number(props["size"])
                if not 1 <= size <= 1024:
                    raise CodeLensError(f"寄存器 {name} 的宽度超出范围。")
                yield {
                    "name": prefix + name,
                    "description": _text(node, "description"),
                    "offset": _hex(offset),
                    "size": size,
                    "access": props["access"],
                    "modified": props.get("modifiedWriteValues", ""),
                    "readAction": props.get("readAction", ""),
                    "reset": _hex(_number(props["resetValue"])) if "resetValue" in props else None,
                    "resetMask": _hex(_number(props["resetMask"])) if "resetMask" in props else None,
                    "fields": self.fields(node, props, size),
                }

    def device(self) -> dict:
        defaults = _properties(self.root, {"size": _text(self.root, "width", "32"), "access": ""})
        peripherals = []
        for raw in self.root.findall("peripherals/peripheral"):
            node = self.resolve(raw)
            props = _properties(node, defaults)
            base = _number(_text(node, "baseAddress"))
            registers = node.find("registers")
            for name, shift in _dimensions(node):
                self._consume(node, name)
                peripherals.append(
                    {
                        "name": name,
                        "base": _hex(base + shift),
                        "description": _text(node, "description"),
                        "registers": list(self.registers(registers, props)) if registers is not None else [],
                    }
                )
        if not peripherals or self.root.tag != "device" or not _text(self.root, "name"):
            raise CodeLensError("请选择含设备名称和外设定义的 CMSIS-SVD 文件。")
        return {"name": _text(self.root, "name"), "peripherals": peripherals}


def parse_svd(data: bytes) -> dict:
    if len(data) > MAX_BYTES:
        raise CodeLensError("SVD 文件不能超过 32 MB。", 413)
    try:
        root = fromstring(data, parser=XMLParser(target=_SvdTree()))
        for element in root.iter():
            element.tag = element.tag.rpartition("}")[2]
        return _Device(root).device()
    except (ParseError, LookupError, ValueError, TypeError, RecursionError) as error:
        raise CodeLensError("无法解析 SVD，请检查 XML 内容与编码。") from error
