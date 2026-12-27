from __future__ import annotations

import itertools
import os
import re
import shutil
import struct
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Request
from starlette.concurrency import run_in_threadpool

from .errors import CodeLensError
from .memory_tools import Layout, Number, convert, layout
from .store import Store
from .workspace import Studio

MAX_UPLOAD = 64 * 1024 * 1024


@dataclass
class Section:
    name: str
    address: int
    size: int
    bank: str
    load: int | None = None


@dataclass
class Report:
    banks: dict[str, tuple[int, int]] = field(default_factory=dict)
    sections: list[Section] = field(default_factory=list)
    modules: Counter = field(default_factory=Counter)
    functions: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    totals: dict | None = None

    def summarize(self, kind: str, relocatable: bool = False) -> dict:
        if not self.sections:
            raise CodeLensError(f"{kind} 中没有找到已分配的输出段。")
        groups = {key: [] for key in self.banks}
        for s in self.sections:
            for load, addr in [(False, s.address), (True, s.load)]:
                if addr is None or (load and addr == s.address):
                    continue
                bank = next(
                    (name for name, (base, cap) in self.banks.items() if base <= addr < base + cap), None
                )
                if not bank:
                    bank = "其他" if self.banks else ("FLASH" if load else s.bank)
                groups.setdefault(bank, []).append(
                    {"name": s.name, "address": hex(addr), "size": s.size, "load": load}
                )
        regions = []
        for name, parts in groups.items():
            start, capacity = self.banks.get(name, (None, None))
            used = end = 0
            # An overlay or a repeated load address occupies the same physical bytes only once.
            for part in sorted(parts, key=lambda p: int(p["address"], 16)):
                address = int(part["address"], 16)
                stop = address + part["size"]
                used += part["size"] if relocatable else max(0, stop - max(address, end))
                end = max(end, stop)
            regions.append(
                {
                    "name": name,
                    "origin": hex(start) if start is not None else None,
                    "capacity": capacity,
                    "used": used,
                    "sections": parts,
                }
            )
        if not self.banks:
            self.notes.append("文件未提供分区容量。分区按段属性或名称推断，图中按实际字节数比较。")
        if any(s.load is not None and s.address != s.load for s in self.sections):
            self.notes.append("初始化数据同时占用运行区和加载区。标注 LMA 的是加载副本。")
        return {
            "format": kind,
            "regions": regions,
            "notes": self.notes,
            "tools": self.tools,
            "totals": self.totals,
            "modules": [{"name": n, "size": v} for n, v in self.modules.most_common(100)],
            "functions": sorted(self.functions, key=lambda f: -f["size"])[:100],
        }


def _bank(name: str, writable: bool = False) -> str:
    if "ccm" in name.lower():
        return "CCMRAM"
    return "RAM" if writable else "FLASH"


_HEX = r"0[xX][0-9a-fA-F]{1,16}"
_MEMORY_ROW = re.compile(rf"^\s*(\S+)\s+({_HEX})\s+({_HEX})(?:\s|$)")
_SECTION = re.compile(rf"^(\s*)([\w.$-]+)\s+({_HEX})\s+({_HEX})(?:\s+(.*))?$")
_LABEL = re.compile(rf"^\s+({_HEX})\s+([_A-Za-z$~][^=]*)$")
_METADATA = re.compile(
    r"^\.(?:debug|zdebug|stab|comment|symtab|strtab|shstrtab|ARM\.attributes|gnu\.attributes|gnu\.build\.attributes|note\.GNU-stack)"
)
_ZERO = re.compile(r"bss|no_?init|heap|stack|noload|zero", re.IGNORECASE)


@dataclass
class CodeBlock:
    name: str
    start: int
    end: int
    module: str
    symbols: dict[int, str] = field(default_factory=dict)

    def functions(self) -> list[dict]:
        if not self.symbols and self.name.startswith(".text."):
            self.symbols[self.start] = self.name[6:]
        addresses = sorted(self.symbols) + [self.end]
        return [
            {"name": self.symbols[a], "size": b - a, "module": self.module}
            for a, b in itertools.pairwise(addresses)
        ]


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def parse_map(text: str) -> dict:
    report = Report()
    header, _, body = text.partition("Linker script and memory map")
    for row in header.partition("Memory Configuration")[2].splitlines():
        if match := _MEMORY_ROW.match(row):
            name, address, length = match.groups()
            if name != "*default*" and int(length, 16):
                report.banks[name] = (int(address, 16), int(length, 16))
    body = (body or text).partition("Cross Reference Table")[0]
    pending = ""
    code = None
    active = False
    for row in body.splitlines():
        row = row.rstrip()
        if pending:
            if row.lstrip().lower().startswith("0x"):
                row = pending + " " + row.lstrip()
            pending = ""
        if re.fullmatch(r"\s*[\w.$-]+", row):
            pending = row
            continue
        if not (m := _SECTION.match(row)):
            if code and (label := _LABEL.match(row)):
                addr = int(label[1], 16)
                if code.start <= addr < code.end and not label[2].startswith("PROVIDE"):
                    code.symbols.setdefault(addr, label[2])
            continue
        indent, name, vma, length, extra = m.groups()
        size, address = int(length, 16), int(vma, 16)
        extra = extra or ""
        if code:
            report.functions.extend(code.functions())
            code = None
        obj = re.search(r"\.(?:o|obj|lo)\)?(?:\s+\(.*\))?$", extra, re.IGNORECASE)
        if not indent or not obj or not report.sections and not _METADATA.match(name):
            active = bool(size and not _METADATA.match(name))
            if not active:
                continue
            load = re.search(rf"load address\s+({_HEX})", extra)
            zero = _ZERO.search(name)
            runtime = bool(zero or re.match(r"^\.(?:s?data|tdata|got|ram)", name, re.IGNORECASE))
            lma = int(load[1], 16) if load and not zero else None
            report.sections.append(Section(name, address, size, _bank(name, runtime), lma))
        if obj and active and size:
            module = _basename(extra)
            report.modules[module] += size
            if name.startswith((".text", ".ramfunc", ".RamFunc", ".itcm", ".gnu.linkonce.t.")):
                code = CodeBlock(name, address, address + size, module)
    if code:
        report.functions.extend(code.functions())
    report.notes.append(
        "MAP 函数体积依输入段和相邻符号地址估算，可能含对齐填充。自定义 NOLOAD 段请用 ELF 核实。"
    )
    return report.summarize("MAP")


def _tool_output(folder: Path, machine: int) -> dict[str, str]:
    from .compiler import discover

    compilers = discover()
    arm = machine == 40
    driver = compilers.get("arm" if arm else "gcc")
    output = {}
    for tool, flags in [
        ("size", []),
        ("objdump", ["-h"]),
        ("nm", ["-n", "-S", "-l", "-C", "--defined-only"]),
    ]:
        name = ("arm-none-eabi-" if arm else "") + tool
        sibling = driver.with_name(name + driver.suffix) if driver else None
        exe = sibling if sibling and sibling.is_file() else shutil.which(name)
        if not exe:
            continue
        try:
            run = subprocess.run(
                [exe, *flags, "image.elf"],
                cwd=folder,
                timeout=6,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={
                    **{k: v for k, v in os.environ.items() if k not in ("CODELENS_AI_API_KEY", "CODELENS_ACCESS_TOKEN")},
                    "LC_ALL": "C",
                    "DEBUGINFOD_URLS": "",
                },
            )
            if not run.returncode:
                output[tool] = run.stdout.decode("utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            continue
    return output


def _elf_tables(raw: bytes):
    if raw[:4] != b"\x7fELF" or raw[4] not in (1, 2) or raw[5] not in (1, 2):
        raise ValueError
    wide = raw[4] == 2
    order = "<" if raw[5] == 1 else ">"
    elf = struct.unpack_from(order + ("HHIQQQIHHHHHH" if wide else "HHIIIIIHHHHHH"), raw, 16)
    kind, machine, _, _, ph, sh, _, _, phlen, phnum, shlen, shnum, names = elf

    def table(start: int, stride: int, count: int, fmt: str):
        record = struct.Struct(order + fmt)
        if count and (stride < record.size or start + count * stride > len(raw) or count > 500000):
            raise ValueError
        for i in range(count):
            yield record.unpack_from(raw, start + i * stride)

    sections = list(table(sh, shlen, shnum, "IIQQQQIIQQ" if wide else "IIIIIIIIII"))
    loads = []
    for h in table(ph, phlen, phnum, "IIQQQQQQ" if wide else "IIIIIIII"):
        if h[0] == 1:
            loads.append(h[3:6] if wide else h[2:5])

    def string(index: int, offset: int) -> str:
        start, length = sections[index][4:6]
        if start + length > len(raw) or offset >= length:
            raise ValueError
        pos = start + offset
        end = raw.find(b"\0", pos, min(pos + 1024, start + length))
        return raw[pos : end if end >= 0 else pos + 1024].decode(errors="replace")

    report = Report()
    symbols = {}
    for idx, item in enumerate(sections):
        label, stype, flags, addr, offset, size, link, _, _, stride = item
        if flags & 2 and size:
            if stype != 8 and offset + size > len(raw):
                raise ValueError
            name = string(names, label) if names else f"#{idx}"
            lma = None
            if stype != 8:
                lma = next(
                    (phys + addr - vma for vma, phys, n in loads if vma <= addr and addr + size <= vma + n),
                    None,
                )
            report.sections.append(Section(name, addr, size, _bank(name, bool(flags & 1)), lma))
        elif stype in (2, 11) and stride:
            for sym in table(offset, stride, size // stride, "IBBHQQ" if wide else "IIIBBH"):
                if wide:
                    key, info, _, owner, value, length = sym
                else:
                    key, value, length, info, _, owner = sym
                if (
                    not length
                    or info & 15 not in (1, 2)
                    or not 0 < owner < shnum
                    or not sections[owner][2] & 2
                ):
                    continue
                fn = info & 15 == 2
                if fn and machine == 40:
                    value &= ~1
                symbols.setdefault((owner, value), (string(link, key), length, fn))
    return report, machine, kind, symbols


def parse_elf(raw: bytes, home: Path) -> dict:
    try:
        report, machine, kind, symbols = _elf_tables(raw)
    except (ValueError, IndexError, struct.error) as error:
        raise CodeLensError("ELF 文件格式无效，或节表已损坏。") from error
    with tempfile.TemporaryDirectory(dir=home) as directory:
        folder = Path(directory)
        (folder / "image.elf").write_bytes(raw)
        tools = _tool_output(folder, machine)
    report.tools = list(tools)
    summary = re.search(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+", tools.get("size", ""), re.MULTILINE)
    if summary:
        report.totals = {"text": int(summary[1]), "data": int(summary[2]), "bss": int(summary[3])}
    loadable = {(s.name, s.address): s for s in report.sections if s.load is not None}
    for line in tools.get("objdump", "").splitlines():
        cols = line.split()
        if (
            len(cols) >= 5
            and cols[0].isdigit()
            and all(re.fullmatch(r"[a-fA-F0-9]+", v) for v in cols[3:5])
            and (section := loadable.get((cols[1], int(cols[3], 16))))
        ):
            section.load = int(cols[4], 16)
    sources = {}
    for line in tools.get("nm", "").splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) != 4 or not re.fullmatch("[a-fA-F0-9]+", fields[0]):
            continue
        label, _, file = fields[3].partition("\t")
        sources[int(fields[0], 16)] = label, _basename(file.partition(" (discriminator")[0]).split(":")[0]
    for (_, addr), (label, length, fn) in symbols.items():
        name, module = sources.get(addr, (label, "")) if kind != 1 else (label, "")
        if module:
            report.modules[module] += length
        if fn:
            report.functions.append({"name": name, "size": length, "module": module})
    if kind == 1:
        report.notes.append("可重定位文件尚未分配链接地址，分别累加各段大小。")
    if not symbols:
        report.notes.append("未找到带长度的符号，可能已剥离符号表。")
    report.notes.append("ELF 模块只统计可由 nm 调试行号归属到源文件的符号。完整模块统计请导入 MAP。")
    return report.summarize("ELF", relocatable=kind == 1)


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    prefix = "/api/projects/{pid}/memory"

    @app.post(prefix)
    async def memory(pid: str, request: Request) -> dict:
        studio.workspace(pid)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_UPLOAD:
                raise CodeLensError("请导入不超过 64 MiB 的 MAP 或 ELF 文件。", 413)
            data.extend(chunk)
        if data.startswith(b"\x7fELF"):
            return await run_in_threadpool(parse_elf, bytes(data), store.home)
        if not data or b"\0" in data:
            raise CodeLensError("请选择 GNU ld MAP 或 ELF 文件。")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030", errors="replace")
        return await run_in_threadpool(parse_map, text)

    @app.post(prefix + "/layout")
    def padding(pid: str, body: Layout) -> dict:
        studio.workspace(pid)
        return layout(body)

    @app.post(prefix + "/bits")
    def bits(pid: str, body: Number) -> dict:
        studio.workspace(pid)
        return convert(body)
