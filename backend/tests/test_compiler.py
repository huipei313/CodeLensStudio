import os
from pathlib import Path

import httpx
import pytest

from codelens import compiler
from codelens.errors import CodeLensError

from .conftest import FIXTURES

SOURCE = (FIXTURES / "m2" / "compare.c").read_text(encoding="utf-8")
DUMP = """
  0 .text.scale_float 00000006 0000 0000 0000 2**2 CONTENTS, LOAD, READONLY, CODE
  1 .data 00000040 0000 0000 0000 2**1 CONTENTS, DATA
  2 .text.scale_fixed 0000000a 0000 0000 0000 2**2 CONTENTS, LOAD, READONLY, CODE
00000000 <scale_float>:
folder/snippet.c:3
  0: vmul.f32 s0, s0, s1
  4: bx lr
00000000 <scale_fixed>:
  0: push {lr}
folder\\snippet.c:9 (discriminator 1)
  2: mul r0, r1
header.h:7
  6: nop
"""


def test_source_locations_and_code_sections():
    result = compiler._disassembly(DUMP, "snippet.c")
    assert result["bytes"] == 16
    assert result["sections"] == {".text.scale_float": 6, ".text.scale_fixed": 10}
    assert [item["line"] for item in result["rows"]] == [3, 3, None, 9, None]
    assert result["rows"][3]["function"] == "scale_fixed"
    with pytest.raises(CodeLensError, match="没有生成"):
        compiler._disassembly("", "snippet.c")


def test_discover_uses_path_configured_arm_and_configured_directory(tmp_path, monkeypatch):
    native = tmp_path / "gcc"
    cross = tmp_path / "bin" / ("arm-none-eabi-gcc.exe" if os.name == "nt" else "arm-none-eabi-gcc")
    cross.parent.mkdir()
    cross.touch()
    monkeypatch.delenv("CODELENS_ARM_GCC", raising=False)
    monkeypatch.setenv("CODELENS_CUBEIDE", str(tmp_path))
    monkeypatch.setattr(compiler.shutil, "which", lambda name: str(native) if name == "gcc" else None)
    assert compiler.discover() == {"gcc": native, "arm": cross}
    other = tmp_path / cross.name
    other.touch()
    monkeypatch.setenv("CODELENS_ARM_GCC", str(other))
    assert compiler.discover()["arm"] == other


@pytest.mark.parametrize(
    "source",
    [
        "  ",
        '#include "../outside.h"',
        "#include <../outside.h>",
        "#inclu\\\nde <outside.h>",
        '#define NAME "outside.h"\n#include NAME',
        '#embed "outside"',
        'asm("nop");',
        '__asm__("nop");',
    ],
)
def test_snippets_cannot_use_local_files_or_inline_assembly(source):
    with pytest.raises(CodeLensError):
        compiler._check_source(source)


def test_compile_api_cache_and_flags(client, firmware_id, monkeypatch, tmp_path):
    commands = []
    tool = tmp_path / "arm-none-eabi-gcc"
    tool.touch()
    tool.with_name("arm-none-eabi-objdump").touch()
    monkeypatch.setattr(compiler, "discover", lambda: {"arm": tool})

    def fake_run(command, directory):
        commands.append(command)
        assert directory.is_relative_to(tmp_path / "home")
        if "-S" in command:
            assert (directory / "snippet.c").read_text(encoding="utf-8") == SOURCE
            (directory / "snippet.s").write_text("mov r0, r1")
        if "-c" in command:
            (directory / "snippet.o").touch()
        return DUMP

    monkeypatch.setattr(compiler, "_run", fake_run)
    url = f"/api/projects/{firmware_id}"
    assert client.get(f"{url}/compilers").json() == {"arm": str(tool)}
    body = {"compiler": "arm", "source": SOURCE, "optimization": "Os", "fpu": "hard"}
    first = client.post(f"{url}/assembly", json=body).json()
    assert not first["cached"] and first["bytes"] == 16
    assert {"-Os", "-mfloat-abi=hard", "-S"} <= set(commands[0])
    assert "-c" in commands[1] and Path(commands[2][0]).name.endswith("objdump")
    windows = {**body, "source": SOURCE.replace("\n", "\r\n")}
    assert client.post(f"{url}/assembly", json=windows).json()["cached"]
    assert len(commands) == 3
    changed = client.post(f"{url}/assembly", json={**body, "optimization": "O0"})
    assert not changed.json()["cached"] and len(commands) == 6
    assert client.post(f"{url}/assembly", json={**body, "options": "-o out"}).status_code == 422
    assert client.post("/api/projects/missing/assembly", json=body).status_code == 404
    assert client.post(f"{url}/assembly", json={"source": SOURCE}).status_code == 400


def test_remote_compile_requires_consent_and_sends_only_snippet_and_flags(client, firmware_id, monkeypatch):
    url = f"/api/projects/{firmware_id}/assembly"
    body = {"compiler": "godbolt", "source": SOURCE, "remote_id": "compiler_id"}
    calls = []

    def post(endpoint, *, json, **options):
        calls.append(json)
        assert endpoint == "https://godbolt.org/api/compiler/compiler_id/compile"
        assert options["timeout"] > 0
        return httpx.Response(
            200,
            request=httpx.Request("POST", endpoint),
            json={
                "code": 0,
                "asm": [{"text": "ret", "address": 8, "opcodes": ["c3"], "source": {"line": 4}}],
            },
        )

    monkeypatch.setattr(compiler.httpx, "post", post)
    assert client.post(url, json=body).status_code == 403
    assert not calls
    result = client.post(url, json={**body, "consent": True}).json()
    assert result["bytes"] == 1 and result["rows"][0]["line"] == 4
    assert set(calls[0]) == {"source", "options"}
    assert calls[0]["source"] == SOURCE and calls[0]["options"]["filters"]["execute"] is False

    def offline(*args, **kwargs):
        raise httpx.ConnectTimeout("offline")

    monkeypatch.setattr(compiler.httpx, "post", offline)
    assert client.post(url, json={**body, "consent": True}).status_code == 502
