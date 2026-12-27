"""Compile a self-contained C/C++ snippet into an object. Never link or run it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from .errors import CodeLensError
from .process import HIDDEN
from .store import Store
from .workspace import Studio

_ARM = "arm-none-eabi-gcc"
_HEADERS = {
    "stdint.h",
    "stddef.h",
    "stdbool.h",
    "limits.h",
    "float.h",
    "math.h",
    "string.h",
    "stdlib.h",
    "stdio.h",
    "stdarg.h",
    "assert.h",
    "stdatomic.h",
    "inttypes.h",
    "ctype.h",
    "time.h",
    "errno.h",
    "cstdint",
    "cstddef",
    "cstring",
    "cmath",
    "array",
    "algorithm",
    "utility",
    "type_traits",
    "limits",
    "vector",
    "string",
    "atomic",
    "numeric",
    "memory",
    "initializer_list",
    "functional",
    "bit",
}
_MAX_OUTPUT = 8 * 1024 * 1024
_WORKERS = threading.BoundedSemaphore(2)


class CompileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=100_000)
    language: Literal["c", "cpp"] = "c"
    compiler: Literal["gcc", "arm", "godbolt"] = "gcc"
    optimization: Literal["O0", "O1", "O2", "Os"] = "O2"
    fpu: Literal["soft", "softfp", "hard"] = "soft"
    remote_id: str = Field(default="", max_length=48, pattern="^[a-zA-Z0-9_-]*$")
    consent: bool = False


@lru_cache(maxsize=4)
def _cube_gcc(custom: str | None) -> Path | None:
    if custom:
        roots = [Path(custom)]
    elif os.name == "nt":
        roots = [p for drive in ("D:/", "C:/") for p in Path(drive).glob("STM32CubeIDE_*")]
        roots += list(Path("C:/ST").glob("STM32CubeIDE_*"))
    else:
        return None
    name = _ARM + (".exe" if os.name == "nt" else "")
    for root in sorted(roots, reverse=True):
        for path in sorted(root.rglob(name), reverse=True):
            if path.is_file():
                return path
    return None


def discover() -> dict[str, Path]:
    compilers = {}
    if native := shutil.which("gcc"):
        compilers["gcc"] = Path(native)
    configured = os.getenv("CODELENS_ARM_GCC")
    if configured:
        path = Path(configured.strip('"'))
        if path.is_absolute() and path.is_file() and path.name.lower() in (_ARM, f"{_ARM}.exe"):
            compilers["arm"] = path
    elif arm := shutil.which(_ARM) or _cube_gcc(os.getenv("CODELENS_CUBEIDE")):
        compilers["arm"] = Path(arm)
    return compilers


def _objdump(compiler: Path) -> Path:
    name = compiler.name.lower().replace("gcc", "objdump")
    path = compiler.with_name(name)
    if path.is_file():
        return path
    if found := shutil.which(name):
        return Path(found)
    raise CodeLensError(f"没有找到 {name}，请安装对应的 GNU binutils。")


def _check_source(source: str) -> None:
    if not source.strip():
        raise CodeLensError("请选中 C/C++ 函数，或输入要编译的代码。")
    # Check after line splicing so a split directive cannot bypass the header allowlist.
    text = re.sub(r"\\[ \t]*(?:\r\n?|\n)", "", source)
    if re.search(
        r"\0|\?\?[=/]|%:|##|\\[uU]|\b(?:__?asm__?|asm|_Pragma|__has_include\w*|__has_embed)\b", text
    ):
        raise CodeLensError("仅支持独立片段，请去掉内联汇编、特殊预处理指令和宏拼接。")
    for line in text.splitlines():
        if "#" not in line:
            continue
        stripped = line.lstrip()
        if stripped.startswith("//") and "*/" not in stripped:
            continue
        if re.fullmatch(r"#\s*(?:define|undef|if|ifdef|ifndef|else|elif|endif)\b[^#]*", stripped):
            continue
        match = re.fullmatch(r"#\s*include\s*<([\w.]+)>\s*(?://[^#]*)?", stripped)
        if not match or match[1] not in _HEADERS:
            raise CodeLensError("只支持常用标准头文件。请选择完整函数，并在片段中补充所需的类型和宏。")


def _run(command: list[str | Path], directory: Path) -> str:
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR") if k in os.environ}
    env.update(TEMP=str(directory), TMP=str(directory), TMPDIR=str(directory), LC_ALL="C")
    try:
        process = subprocess.Popen(
            command,
            cwd=directory,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=os.name != "nt",
            creationflags=HIDDEN,
        )
        try:
            stdout, stderr = process.communicate(timeout=15)
        except subprocess.TimeoutExpired as exc:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                    creationflags=HIDDEN,
                )
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.kill()
            process.communicate()
            raise CodeLensError("编译超时，请缩小选区。", 408) from exc
    except OSError as exc:
        raise CodeLensError("无法启动本地工具链，请检查安装和访问权限。") from exc
    if process.returncode:
        details = stderr.decode("utf-8", "replace").replace(str(directory), ".")
        raise CodeLensError(f"编译失败，请确认片段可独立编译。\n{details.strip()[:1800]}")
    if len(stdout) > _MAX_OUTPUT:
        raise CodeLensError("反汇编结果过大，请缩小选区。")
    return stdout.decode("utf-8", "replace")


def _disassembly(dump: str, filename: str) -> dict:
    sections = {}
    rows = []
    line = None
    function = ""
    for text in dump.splitlines():
        if section := re.match(r"\s*\d+\s+(\S+)\s+([0-9a-f]+)\s+.*\bCODE\b", text):
            if size := int(section[2], 16):
                sections[section[1]] = size
        elif symbol := re.match(r"^[0-9a-f]+ <(.+)>:$", text):
            function, line = symbol[1], None
        elif instruction := re.match(r"^\s*([0-9a-f]+):\s+(.+)$", text):
            rows.append(
                {
                    "address": instruction[1],
                    "text": instruction[2].expandtabs(8).strip(),
                    "line": line,
                    "function": function,
                }
            )
        elif location := re.search(r"([^\\/:]+):(\d+)(?: \(discriminator \d+\))?$", text):
            line = int(location[2]) if location[1] == filename else None
    if not rows or not sections:
        raise CodeLensError("没有生成可执行代码。请包含函数定义，或降低优化等级后重试。")
    return {"rows": rows, "bytes": sum(sections.values()), "sections": sections}


def _local(body: CompileRequest, compiler: Path, objdump: Path, directory: Path) -> dict:
    filename = "snippet." + body.language
    (directory / filename).write_text(body.source, encoding="utf-8", newline="\n")
    target = []
    if body.compiler == "arm":
        target = ["-mthumb", "-march=armv7e-m", f"-mfloat-abi={body.fpu}"]
        if body.fpu != "soft":
            target.append("-mfpu=fpv4-sp-d16")
    elif body.fpu != "soft":
        raise CodeLensError("浮点 ABI 选项仅适用于 Arm 交叉编译器。")
    options = [
        "-" + body.optimization,
        "-gdwarf-4",
        "-ffunction-sections",
        "-fkeep-static-functions",
        "-fmax-errors=5",
        "-include",
        "stdint.h",
        "-include",
        "stddef.h",
    ]
    _run([compiler, *target, *options, "-S", filename, "-o", "snippet.s"], directory)
    assembly = directory / "snippet.s"
    if assembly.stat().st_size > _MAX_OUTPUT:
        raise CodeLensError("生成的汇编文件过大，请缩小选区。")
    # Assembler directives can read arbitrary files even when C includes are restricted.
    if re.search(rb"\.(?:incbin|include|macro|rept)\b", assembly.read_bytes(), re.IGNORECASE):
        raise CodeLensError("片段包含不支持的汇编指令。")
    _run([compiler, *target, "-c", "snippet.s", "-o", "snippet.o"], directory)
    if (directory / "snippet.o").stat().st_size > _MAX_OUTPUT:
        raise CodeLensError("目标文件过大，请缩小选区。")
    dump = _run([objdump, "-h", "-w", "-d", "-l", "-C", "--no-show-raw-insn", "snippet.o"], directory)
    return {**_disassembly(dump, filename), "flags": " ".join([*target, *options])}


def _godbolt(body: CompileRequest) -> dict:
    if not body.consent:
        raise CodeLensError("使用公开 Godbolt 服务前需明确同意发送本次代码。", 403)
    compiler_id = body.remote_id or ("cg132" if body.language == "c" else "g132")
    flags = "-" + body.optimization
    payload = {
        "source": body.source,
        "options": {
            "userArguments": flags,
            "filters": {"binaryObject": True, "execute": False, "demangle": True},
        },
    }
    try:
        response = httpx.post(
            f"https://godbolt.org/api/compiler/{compiler_id}/compile",
            json=payload,
            headers={"Accept": "application/json"},
            timeout=15,
        )
        response.raise_for_status()
        result = response.json()
        if result["code"] != 0:
            details = "\n".join(row["text"] for row in result.get("stderr", []))
            raise CodeLensError(f"Godbolt 编译失败。\n{details[:1800]}")
        rows = []
        sizes = []
        for item in result["asm"]:
            if not item["text"].strip():
                continue
            source = item.get("source") or {}
            line = None if source.get("file") and not source.get("mainsource") else source.get("line")
            address = item.get("address")
            rows.append(
                {
                    "address": f"{address:x}" if isinstance(address, int) else "",
                    "function": "",
                    "line": line,
                    "text": item["text"].strip(),
                }
            )
            if item.get("opcodes"):
                sizes.append(len(item["opcodes"]))
        if not rows:
            raise CodeLensError("Godbolt 没有返回汇编指令。")
        return {"rows": rows, "bytes": sum(sizes) if sizes else None, "sections": {}, "flags": flags}
    except (httpx.HTTPError, KeyError, AttributeError, TypeError, ValueError) as exc:
        raise CodeLensError("Godbolt 不可用，请检查网络和编译器 ID，或切换到本机 GCC。", 502) from exc


def compile_source(body: CompileRequest, home: Path) -> dict:
    source = body.source.replace("\r\n", "\n").replace("\r", "\n")
    body = body.model_copy(update={"source": source})
    _check_source(source)
    if body.compiler == "godbolt":
        return {**_godbolt(body), "cached": False}
    compiler = discover().get(body.compiler)
    if not compiler:
        raise CodeLensError("未找到所选编译器，请检查 PATH 或 CODELENS_ARM_GCC 配置。")
    objdump = _objdump(compiler)
    cache = home / "assembly"
    cache.mkdir(exist_ok=True)
    stamp = [(str(tool), tool.stat().st_mtime_ns) for tool in (compiler, objdump)]
    digest = hashlib.sha256(f"1:{stamp}:{body.model_dump_json()}".encode()).hexdigest()
    path = cache / f"{digest}.json"
    with _WORKERS, tempfile.TemporaryDirectory(dir=cache) as temp:
        if path.exists():
            try:
                return {**json.loads(path.read_bytes()), "cached": True}
            except (OSError, ValueError, TypeError):
                pass
        directory = Path(temp)
        result = _local(body, compiler, objdump, directory)
        temporary = directory / "result.json"
        temporary.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        return {**result, "cached": False}


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    @app.get("/api/projects/{pid}/compilers")
    def compilers(pid: str) -> dict:
        studio.workspace(pid)
        return {name: str(path) for name, path in discover().items()}

    @app.post("/api/projects/{pid}/assembly")
    def assembly(pid: str, body: CompileRequest) -> dict:
        studio.workspace(pid)
        return compile_source(body, store.home)
