import json
from contextlib import contextmanager

import httpx
import pytest

from codelens import svd
from codelens.errors import CodeLensError
from codelens.svd_parser import parse_svd

from .conftest import FIXTURES, wait

DATA = (FIXTURES / "m2" / "device.svd").read_bytes()


def test_inherited_registers_fields_and_enum_values():
    device = parse_svd(DATA)
    assert device["name"] == "DemoDevice"
    timer, derived = device["peripherals"]
    assert derived["base"] == "0x40002000"
    assert derived["registers"] == timer["registers"]
    ctrl, status, shadow, *channels = timer["registers"]
    assert (ctrl["name"], ctrl["size"], ctrl["access"], ctrl["reset"]) == ("CTRL", 32, "read-write", "0x2")
    busy, pending, mode, enable = ctrl["fields"]
    assert (busy["offset"], busy["access"]) == (15, "read-only")
    assert (pending["offset"], pending["modified"]) == (8, "oneToClear")
    assert (mode["offset"], mode["width"]) == (1, 2)
    assert [item["value"] for item in mode["enums"]] == ["0x0", "0x1", "0x2", None]
    assert enable["width"] == 1
    assert (status["fields"][0]["offset"], status["fields"][0]["name"]) == (0, "ACTIVE")
    assert (shadow["access"], shadow["offset"], shadow["reset"]) == ("write-only", "0x8", "0x2")
    assert shadow["fields"][-1]["access"] == "write-only"
    assert [c["offset"] for c in channels] == ["0x40", "0x44", "0x60", "0x64"]
    assert channels[-1]["name"] == "CHANNEL[1].CFGB"
    field = channels[-1]["fields"][0]
    assert (field["name"], field["offset"], field["enums"]) == ("SEL3", 4, mode["enums"])


def test_derived_field_only_relocates_bits_and_keeps_the_original_width():
    data = DATA.replace(b"TIMER0.CTRL.BUSY", b"TIMER0.CTRL.MODE")
    field = parse_svd(data)["peripherals"][0]["registers"][1]["fields"][0]
    assert (field["name"], field["offset"], field["width"]) == ("ACTIVE", 0, 2)
    assert field["enums"][1]["value"] == "0x1"


def test_wide_addresses_and_values_retain_all_bits():
    data = DATA.replace(b"<size>32", b"<size>64").replace(b"0x40001000", b"0xFFFFFFFFFFFFF123")
    data = data.replace(b"<resetValue>0x2", b"<resetValue>0x8000000000000001")
    timer = parse_svd(data)["peripherals"][0]
    assert timer["base"] == "0xFFFFFFFFFFFFF123"
    assert timer["registers"][0]["reset"] == "0x8000000000000001"


def test_namespaced_svd_and_masked_enum():
    data = DATA.replace(b"<device ", b'<device xmlns="urn:svd" ').replace(b"#10", b"#1x")
    mode = parse_svd(data)["peripherals"][0]["registers"][0]["fields"][2]
    assert mode["enums"][2]["mask"] == "0x2"


@pytest.mark.parametrize(
    "data",
    [
        b"<device/>",
        b"<bad",
        b'<!DOCTYPE device [<!ENTITY x "abc">]><device>&x;</device>',
        DATA.replace(b'derivedFrom="CTRL"', b'derivedFrom="SHADOW"'),
        DATA.replace(b'derivedFrom="CTRL"', b'derivedFrom="MISSING"'),
        DATA.replace(b"[2:1]", b"[32:1]"),
        DATA.replace(b"<dim>2", b"<dim>70000"),
    ],
)
def test_invalid_svd_rejected(data):
    with pytest.raises(CodeLensError):
        parse_svd(data)


def test_upload_is_project_scoped_and_a_failed_import_preserves_the_device(client, firmware_id):
    url = f"/api/projects/{firmware_id}/svd"
    assert client.get(url).json() is None
    result = client.post(url, content=DATA, headers={"Content-Type": "application/octet-stream"})
    assert result.status_code == 200
    assert client.post(url, content=b"invalid").status_code == 400
    assert wait(client, client.post(f"/api/projects/{firmware_id}/open"))["status"] == "done"
    assert client.get(url).json() == result.json()
    other = wait(client, client.post("/api/projects/local", json={"path": str(FIXTURES / "pyapp")}))
    assert client.get(f"/api/projects/{other['project_id']}/svd").json() is None
    assert client.post("/api/projects/unknown/svd", content=DATA).status_code >= 400


def test_cached_index_and_device_stay_available_offline(client, firmware_id, monkeypatch):
    url = f"/api/projects/{firmware_id}/svd"
    path = "data/Synthetic/DemoDevice.svd"
    requests = []

    def download(address):
        requests.append(address)
        if address == svd.INDEX:
            return json.dumps({"tree": [{"type": "blob", "path": path}]}).encode()
        assert address == svd.RAW + path
        return DATA

    monkeypatch.setattr(svd, "_download", download)
    assert client.post(url + "/online", json={"path": "../../device.svd"}).status_code == 400
    assert client.get(url + "/index?q=DEMO").json()["results"] == [{"path": path, "cached": False}]
    assert client.post(url + "/online", json={"path": path}).json()["name"] == "DemoDevice"
    assert requests == [svd.INDEX, svd.RAW + path]

    def offline(address):
        assert address == svd.INDEX
        raise CodeLensError("离线", 503)

    monkeypatch.setattr(svd, "_download", offline)
    found = client.get(url + "/index?q=demo&refresh=true").json()
    assert "离线" in found["message"]
    assert found["results"][0]["cached"]
    assert client.post(url + "/online", json={"path": path}).status_code == 200
    assert client.post(url + "/online", json={"path": "data/other.svd"}).status_code == 400


def test_broken_index_is_replaced_without_losing_the_device(client, firmware_id, tmp_path, monkeypatch):
    url = f"/api/projects/{firmware_id}/svd"
    assert client.post(url, content=DATA).status_code == 200
    index = tmp_path / "home" / "svd" / "index.json"
    index.write_bytes(b"[")
    path = "data/Demo/Device.svd"
    assert client.post(url + "/online", json={"path": path}).status_code == 400
    tree = {"tree": [{"type": "blob", "path": path}]}
    monkeypatch.setattr(svd, "_download", lambda _: json.dumps(tree).encode())
    assert client.get(url + "/index?q=Demo").json()["total"] == 1
    assert json.loads(index.read_bytes()) == [path]
    assert client.get(url).json()["name"] == "DemoDevice"


def test_offline_without_cache_has_a_friendly_error(client, firmware_id, monkeypatch):
    requests = []

    @contextmanager
    def timeout(method, url, **kwargs):
        requests.append((method, url, kwargs["timeout"]))
        raise httpx.ReadTimeout("offline")
        yield

    monkeypatch.setattr(svd.httpx, "stream", timeout)
    monkeypatch.setattr(svd.time, "sleep", lambda seconds: None)
    result = client.get(f"/api/projects/{firmware_id}/svd/index?q=demo")
    assert result.status_code == 503 and "导入本地文件" in result.json()["detail"]
    assert requests == [("GET", svd.INDEX, 10)] * 3
