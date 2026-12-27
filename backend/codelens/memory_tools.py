import math
import re
import struct
from typing import Literal

import tree_sitter_c
from pydantic import BaseModel, Field
from tree_sitter import Language, Node, Parser

from .errors import CodeLensError


class Layout(BaseModel):
    source: str = Field(min_length=1, max_length=24000)
    abi: Literal["ILP32", "LP64", "LLP64"] = "ILP32"
    pack: Literal[1, 2, 4, 8] = 8


def _scalar_size(type_name: str, abi: str) -> int:
    name = " ".join(w for w in type_name.split() if w not in ("signed", "unsigned")) or "int"
    if match := re.fullmatch(r"u?int(8|16|32|64)_t", name):
        return int(match[1]) // 8
    if name in ("char", "bool", "_Bool"):
        return 1
    if name in ("short", "short int"):
        return 2
    if name in ("int", "float"):
        return 4
    if name in ("long", "long int"):
        return 8 if abi == "LP64" else 4
    if name in ("long long", "long long int", "double"):
        return 8
    if name in ("*", "intptr_t", "uintptr_t", "size_t", "ptrdiff_t"):
        return 4 if abi == "ILP32" else 8
    raise CodeLensError(f"无法确定 {type_name} 的大小，请换成基础类型或定宽整数。")


def _member(node: Node, type_name: str, abi: str) -> tuple[str, int, int]:
    count = 1
    while node.type == "pointer_declarator":
        node = node.child_by_field_name("declarator")
        type_name = "*"
    while node.type == "array_declarator":
        length = node.child_by_field_name("size")
        if not length or not re.fullmatch(rb"[1-9][0-9]{0,8}", length.text):
            raise CodeLensError("数组长度需要使用正十进制整数。")
        count *= int(length.text)
        if count > 2**32:
            raise CodeLensError("数组过大。")
        node = node.child_by_field_name("declarator")
    if node.type != "field_identifier":
        raise CodeLensError("只支持普通字段、指针和定长数组。")
    unit = _scalar_size(type_name, abi)
    return node.text.decode(), unit * count, unit


def layout(spec: Layout) -> dict:
    source = spec.source.strip()
    if "{" not in source:
        source = f"struct Preview {{ {source}\n}};"
    if source.endswith("}"):
        source += ";"
    tree = Parser(Language(tree_sitter_c.language())).parse(source.encode())
    nodes = [n for n in tree.root_node.named_children if n.type != "comment"]
    if tree.root_node.has_error or len(nodes) != 1:
        raise CodeLensError("请粘贴单个 C 结构体或以分号结尾的字段列表。")
    top = nodes[0]
    if top.type == "type_definition":
        top = top.child_by_field_name("type")
    body = top.child_by_field_name("body")
    if (
        top.type != "struct_specifier"
        or body is None
        or re.search(rb"\b(?:__attribute__|_Alignas|alignas)\b", top.text)
    ):
        raise CodeLensError("请使用普通 struct 声明，并通过对齐选项设置打包方式。")
    offset, padding, alignment = 0, 0, 1
    rows = []
    for field in body.named_children:
        if field.type == "comment":
            continue
        if field.type != "field_declaration" or any(
            n.type in ("bitfield_clause", "alignas_qualifier") for n in field.named_children
        ):
            raise CodeLensError("暂不支持位域、预处理指令或显式对齐。")
        declarators = field.children_by_field_name("declarator")
        if not declarators:
            raise CodeLensError("无法推算匿名成员的大小。")
        kind = field.child_by_field_name("type").text.decode()
        for node in declarators:
            name, size, unit = _member(node, kind, spec.abi)
            align = min(spec.pack, unit)
            gap = -offset % align
            offset += gap
            padding += gap
            alignment = max(alignment, align)
            rows.append({"name": name, "offset": offset, "size": size, "align": align, "gap": gap})
            offset += size
    if not rows:
        raise CodeLensError("结构体没有字段。")
    tail = -offset % alignment
    return {
        "size": offset + tail,
        "align": alignment,
        "padding": padding + tail,
        "tail": tail,
        "fields": rows,
    }


class Number(BaseModel):
    format: Literal["float32", "float64", "Q15", "Q31"]
    mode: Literal["hex", "decimal"]
    value: str = Field(min_length=1, max_length=128)


def convert(spec: Number) -> dict:
    width = {"float32": 32, "float64": 64, "Q15": 16, "Q31": 32}[spec.format]
    fixed = spec.format.startswith("Q")
    codec = ">f" if width == 32 else ">d"
    scale = 1 << (width - 1)
    text = spec.value.strip()
    if spec.mode == "hex":
        if not re.fullmatch(r"(?:0[xX])?[0-9A-Fa-f]+", text) or int(text, 16) >= 1 << width:
            raise CodeLensError(f"请输入 {width} 位以内的十六进制数。")
        raw = int(text, 16)
    else:
        try:
            number = float(text)
            if fixed:
                if not math.isfinite(number) or not -1 <= number <= 1 - 1 / scale:
                    raise CodeLensError(f"{spec.format} 的范围为 −1 到 {1 - 1 / scale}。")
                raw = round(number * scale) % (2 * scale)
            else:
                raw = int.from_bytes(struct.pack(codec, number))
        except (ValueError, OverflowError) as error:
            raise CodeLensError("请输入有效且未超出范围的数值。") from error
    bits = f"{raw:0{width}b}"
    result = {"hex": f"0x{raw:0{width // 4}X}", "bits": bits, "sign": int(bits[0])}
    if fixed:
        signed = raw if raw < scale else raw - 2 * scale
        return dict(**result, decimal=str(signed / scale), signed=signed, scale=scale)
    decoded = struct.unpack(codec, raw.to_bytes(width // 8))[0]
    exp_bits = 8 if width == 32 else 11
    exponent = int(bits[1 : 1 + exp_bits], 2)
    bias = (1 << (exp_bits - 1)) - 1
    kind = "规格化数"
    if not math.isfinite(decoded):
        kind = "NaN" if math.isnan(decoded) else "无穷大"
    elif not exponent:
        kind = "非规格化数" if decoded else "零"
    return dict(
        **result, decimal=str(decoded), exponent=exponent, bias=bias, fraction=bits[1 + exp_bits :], kind=kind
    )
