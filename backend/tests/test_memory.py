import pytest

from codelens import memory
from codelens.errors import CodeLensError
from codelens.memory_tools import Layout, Number, convert, layout

from .conftest import FIXTURES

FIXTURE = FIXTURES / "m2"
MAP = (FIXTURE / "memory.map").read_bytes()
ELF = (FIXTURE / "memory.elf").read_bytes()
PACKET = (FIXTURE / "memory.c").read_text(encoding="utf-8").split("\n\n")[1]


def test_memory_view_excludes_discarded_debug_and_bss_load_address(client, firmware_id):
    response = client.post(f"/api/projects/{firmware_id}/memory", content=MAP)
    assert response.status_code == 200
    data = response.json()
    banks = {r["name"]: (r["used"], r["capacity"]) for r in data["regions"]}
    assert banks == {"FLASH": (68, 128), "RAM": (20, 64), "CCMRAM": (16, 64)}
    assert data["regions"][0]["sections"][-1] == {
        "name": ".data",
        "size": 4,
        "address": "0x10040",
        "load": True,
    }
    assert [(m["name"], m["size"]) for m in data["modules"]] == [
        ("reader.o", 64),
        ("signal.o", 20),
        ("libio.a(bus.o)", 12),
    ]
    assert [(f["name"], f["size"]) for f in data["functions"]] == [
        ("sample", 32),
        ("scale", 16),
        ("read16", 8),
        ("read8", 4),
    ]


def test_map_without_memory_config_merges_overlapping_addresses():
    report = memory.parse_map(".text 0x0 0x20\n.text.shared 0x10 0x20\n.bss 0x100 0x10\n")
    assert [(r["name"], r["used"], r["capacity"]) for r in report["regions"]] == [
        ("FLASH", 48, None),
        ("RAM", 16, None),
    ]


def test_elf_without_external_tools(client, firmware_id, monkeypatch):
    monkeypatch.setattr(memory, "_tool_output", lambda *_: {})
    data = client.post(f"/api/projects/{firmware_id}/memory", content=ELF).json()
    assert data["format"] == "ELF"
    assert data["totals"] is None
    assert all(r["capacity"] is None for r in data["regions"])
    assert {r["name"]: r["used"] for r in data["regions"]} == {"FLASH": 76, "RAM": 20, "CCMRAM": 16}
    assert [(f["name"], f["size"]) for f in data["functions"]] == [("sample", 52), ("scale", 20)]


def test_binutils_enrich_elf_without_recounting_symbols(tmp_path, monkeypatch):
    outputs = {
        "size": "text data bss dec hex filename\n 72 4 32 108 6c image.elf\n",
        "objdump": "1 .data 00000004 00020000 00010048 00002000 2**2",
        "nm": "00010014 00000034 T sample\tbuild/memory.c:17\n00010000 00000014 T scale\tbuild/memory.c:13\n",
    }
    monkeypatch.setattr(memory, "_tool_output", lambda *_: outputs)
    data = memory.parse_elf(ELF, tmp_path)
    assert data["totals"] == {"text": 72, "data": 4, "bss": 32}
    assert data["modules"] == [{"name": "memory.c", "size": 72}]
    assert not list(tmp_path.iterdir())


def test_stripped_elf_still_shows_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "_tool_output", lambda *_: {})
    stripped = bytearray(ELF)
    offset = int.from_bytes(ELF[32:36], "little")
    for i in range(int.from_bytes(ELF[48:50], "little")):
        type_addr = offset + 40 * i + 4
        if int.from_bytes(ELF[type_addr : type_addr + 4], "little") == 2:
            stripped[type_addr] = 0
    data = memory.parse_elf(bytes(stripped), tmp_path)
    assert len(data["regions"]) == 3 and not data["functions"]
    assert any("剥离" in note for note in data["notes"])


def test_invalid_image_invalid_project_and_upload_limit(client, firmware_id, monkeypatch):
    url = f"/api/projects/{firmware_id}/memory"
    for raw in (b"", b"\0", b"text", ELF[:50], b"\x7fELF"):
        assert client.post(url, content=raw).status_code == 400
    assert client.post("/api/projects/unknown/memory", content=MAP).status_code == 404
    monkeypatch.setattr(memory, "MAX_UPLOAD", 32)
    assert client.post(url, content=MAP).status_code == 413


def test_layout_natural_and_packed(client, firmware_id):
    url = f"/api/projects/{firmware_id}/memory/layout"
    result = client.post(url, json={"source": PACKET}).json()
    assert (result["size"], result["padding"], result["tail"]) == (16, 5, 2)
    assert [field["offset"] for field in result["fields"]] == [0, 4, 8]
    packed = client.post(url, json={"source": PACKET, "pack": 1}).json()
    assert packed["size"] == 11 and packed["padding"] == 0
    assert [field["offset"] for field in packed["fields"]] == [0, 1, 5]


def test_layout_pointer_width_and_arrays():
    fields = "char x; unsigned long y; int *p, row[2][3];"
    for abi, offsets in [("ILP32", [0, 4, 8, 12]), ("LLP64", [0, 4, 8, 16]), ("LP64", [0, 8, 16, 24])]:
        data = layout(Layout(source=fields, abi=abi))
        assert [f["offset"] for f in data["fields"]] == offsets
        assert data["fields"][-1]["size"] == 24


@pytest.mark.parametrize(
    "source",
    [
        "char flexible[];",
        "int bit:1;",
        "device_t unknown;",
        "struct Bad {",
        "int f(void);",
        "_Alignas(8) int v;",
    ],
)
def test_unsupported_layout_raises_instead_of_guessing(source):
    with pytest.raises(CodeLensError):
        layout(Layout(source=source))


@pytest.mark.parametrize(
    ("kind", "raw", "number"),
    [
        ("float32", "0x3F800000", "1.0"),
        ("float32", "0x80000000", "-0.0"),
        ("float64", "0xBFE0000000000000", "-0.5"),
        ("Q15", "0x8000", "-1.0"),
        ("Q15", "0x4000", "0.5"),
        ("Q31", "0xC0000000", "-0.5"),
        ("Q31", "0x7FFFFFFF", str(1 - 2**-31)),
    ],
)
def test_bit_round_trip(kind, raw, number):
    decoded = convert(Number(format=kind, mode="hex", value=raw))
    assert decoded["decimal"] == number
    assert int(decoded["bits"], 2) == int(raw, 16)
    encoded = convert(Number(format=kind, mode="decimal", value=number))
    assert encoded["hex"] == raw


def test_bits_api_non_finite_subnormal_and_invalid(client, firmware_id):
    url = f"/api/projects/{firmware_id}/memory/bits"
    for raw, label in [("7fc00000", "NaN"), ("ff800000", "无穷大"), ("00000001", "非规格化数")]:
        res = client.post(url, json={"format": "float32", "mode": "hex", "value": raw}).json()
        assert res["kind"] == label and len(res["fraction"]) == 23
    for mode, value in [("hex", "10000"), ("decimal", "1"), ("decimal", "-2"), ("hex", "xyz")]:
        assert client.post(url, json={"format": "Q15", "mode": mode, "value": value}).status_code == 400
