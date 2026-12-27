import pymupdf as pdf
import pytest
from fastapi.testclient import TestClient

from codelens import manuals
from codelens.api import create_app

from .conftest import FIXTURES, wait

MANUAL = FIXTURES / "m2" / "manual.pdf"


def mount(client, pid, data=None, name="manual.pdf"):
    response = client.post(
        f"/api/projects/{pid}/manuals",
        params={"name": name},
        content=MANUAL.read_bytes() if data is None else data,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_manual_persistence_and_reverse_links(tmp_path):
    home = tmp_path / "local"
    with TestClient(create_app(home), base_url="http://localhost") as client:
        pid = wait(client, client.post("/api/projects/local", json={"path": str(FIXTURES / "m2")}))[
            "project_id"
        ]
        base = f"/api/projects/{pid}/manuals"
        first = mount(client, pid)
        assert first["pages"] == first["searchable"] == 3
        assert mount(client, pid, name="duplicate.pdf") == first
        with pdf.open(MANUAL) as doc:
            doc.select([1])
            second = mount(client, pid, doc.tobytes(), "摘录.pdf")
        assert len(client.get(base).json()["manuals"]) == 2
        for mid, expected in [(first["id"], 2), (second["id"], 1)]:
            result = client.get(f"{base}/{mid}/search", params={"q": "ctrl"}).json()["results"]
            assert [r["page"] for r in result] == [expected]
            hit = result[0]
            assert "CTRL" in hit["snippet"] and len(hit["rects"]) == 1
            rect = hit["rects"][0]
            assert 0 <= rect[0] < rect[2] <= 1 and 0 <= rect[1] < rect[3] <= 1
            pin = {"file": "timer.c", "line": 10, "page": expected, "manual": mid, "rect": rect}
            link = client.post(f"{base}/anchors", json=pin)
            assert link.status_code == 201 and "CTRL" in link.json()["excerpt"]
    with TestClient(create_app(home), base_url="http://localhost") as reopened:
        assert wait(reopened, reopened.post(f"/api/projects/{pid}/open"))["status"] == "done"
        library = reopened.get(base).json()
        assert len(library["manuals"]) == len(library["anchors"]) == 2
        assert all(a["file"] == "timer.c" and a["line"] == 10 for a in library["anchors"])
        assert reopened.get(f"{base}/{first['id']}/content").content == MANUAL.read_bytes()
        assert reopened.delete(f"{base}/{first['id']}").status_code == 204
        assert reopened.get(f"{base}/{first['id']}/content").status_code == 404
        remaining = reopened.get(base).json()["anchors"]
        assert len(remaining) == 1 and remaining[0]["manual"] == second["id"]
        assert reopened.delete(f"{base}/anchors/{remaining[0]['id']}").status_code == 204
        assert reopened.get(base).json()["anchors"] == []


def test_chinese_text_layer_and_scanned_page(client, firmware_id):
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((32, 55), "控制寄存器", fontname="china-s")
        doc.new_page()
        manual = mount(client, firmware_id, doc.tobytes(), "中文手册.pdf")
    assert manual["pages"] == 2 and manual["searchable"] == 1
    base = f"/api/projects/{firmware_id}/manuals"
    hit = client.get(f"{base}/{manual['id']}/search", params={"q": "寄存器"}).json()["results"][0]
    assert hit["page"] == 1 and hit["snippet"] == "控制寄存器"
    pin = {"file": "Core/main.c", "line": 1, "manual": manual["id"], "page": 1, "rect": hit["rects"][0]}
    assert client.post(f"{base}/anchors", json=pin).json()["excerpt"] == "寄存器"


def test_rotated_page_and_search(client, firmware_id):
    mid = mount(client, firmware_id)["id"]
    base = f"/api/projects/{firmware_id}/manuals"
    url = f"{base}/{mid}/search"
    assert client.get(url, params={"q": "absent"}).json() == {"results": [], "next": None}
    assert client.get(url, params={"q": "   "}).status_code == 400
    hits = client.get(url, params={"q": "Timing diagram"}).json()["results"]
    rect = hits[0]["rects"][0]
    assert hits[0]["page"] == 3 and rect[0] > 0.7 and rect[3] < 0.5
    pin = {"file": "Core/main.c", "line": 4, "page": 3, "manual": mid, "rect": rect}
    assert client.post(f"{base}/anchors", json=pin).json()["excerpt"] == "Timing diagram"
    whole = client.post(f"{base}/anchors", json={**pin, "rect": None, "excerpt": "diagram"})
    assert whole.json()["rect"] is None and whole.json()["excerpt"] == "diagram"
    assert client.get(f"{base}/{mid}/content", headers={"Range": "bytes=0-3"}).content == b"%PDF"


def test_project_isolation_and_invalid_locations(client, firmware_id):
    mid = mount(client, firmware_id)["id"]
    other = wait(client, client.post("/api/projects/local", json={"path": str(FIXTURES / "pyapp")}))[
        "project_id"
    ]
    base = f"/api/projects/{firmware_id}/manuals"
    url = f"/api/projects/{other}/manuals"
    assert client.get(url).json() == {"manuals": [], "anchors": []}
    assert client.get(f"{url}/{mid}/content").status_code == 404
    assert client.delete(f"{url}/{mid}").status_code == 404
    pin = {"file": "Core/main.c", "line": 1, "page": 1, "manual": mid}
    for invalid in [
        {"rect": [1, 0, 0, 1]},
        {"rect": [-1, 0, 1, 1]},
        {"line": 99999},
        {"line": 0},
        {"file": "../main.c"},
        {"page": 5},
        {"manual": ".."},
    ]:
        assert client.post(f"{base}/anchors", json={**pin, **invalid}).status_code in (400, 404, 422)
    key = client.post(f"{base}/anchors", json=pin).json()["id"]
    assert client.delete(f"{url}/anchors/{key}").status_code == 404
    assert len(client.get(base).json()["anchors"]) == 1


@pytest.mark.parametrize("name,data", [("a.txt", b"ignored"), ("a.pdf", b""), ("a.pdf", b"%PDF-truncated")])
def test_invalid_manual(client, firmware_id, name, data):
    url = f"/api/projects/{firmware_id}/manuals"
    response = client.post(url, params={"name": name}, content=data)
    assert response.status_code == 400 and client.get(url).json()["manuals"] == []


def test_binary_upload_only_accepts_same_origin(client, firmware_id):
    url = f"/api/projects/{firmware_id}/manuals?name=test.pdf"
    for origin in ("http://127.0.0.1:9000", "https://127.0.0.1", "null", "http://["):
        r = client.post(url, headers={"Origin": origin}, content=MANUAL.read_bytes())
        assert r.status_code == 403
    r = client.post(url, headers={"Origin": "http://127.0.0.1"}, content=MANUAL.read_bytes())
    assert r.status_code == 201


def test_limit_and_no_partial_file(client, firmware_id, tmp_path, monkeypatch):
    monkeypatch.setattr(manuals, "_MAX_FILE", 10)
    url = f"/api/projects/{firmware_id}/manuals"
    assert client.post(url, params={"name": "doc.pdf"}, content=MANUAL.read_bytes()).status_code == 413
    assert not list((tmp_path / "home" / "manuals").iterdir())


def test_zero_size_page_rect_normalisation():
    class FakePage:
        rect = pdf.Rect(0, 0, 0, 0)
        rotation_matrix = pdf.Matrix(1, 0, 0, 1, 0, 0)

    assert manuals._normalised(FakePage(), pdf.Rect(0, 0, 0, 0)) == [0, 0, 0, 0]
