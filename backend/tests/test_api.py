import json
from pathlib import Path

import pytest

from codelens import workspace as workspace_module

from .conftest import FIXTURES, wait


def snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def test_import_builds_overview_without_touching_the_directory(client, project_copy):
    before = snapshot(project_copy)
    job = wait(client, client.post("/api/projects/local", json={"path": str(project_copy)}))
    assert (job["status"], job["error"]) == ("done", None)
    data = client.get(f"/api/projects/{job['project_id']}").json()
    assert data["stats"]["files"] == 7
    assert data["stats"]["user_files"] == 4
    assert data["stats"]["noise_files"] == {"vendor": 2, "test": 1}
    assert next(e["name"] for e in data["entries"] if e["noise"] is None) == "main"
    assert data["audit"]["high"] >= 1
    assert snapshot(project_copy) == before


def test_second_open_uses_the_cache_and_sees_edits(client, project_copy):
    path = {"path": str(project_copy)}
    pid = wait(client, client.post("/api/projects/local", json=path))["project_id"]
    url = f"/api/projects/{pid}"
    assert client.get(url).json()["stats"]["parsed"] == 7
    wait(client, client.post(f"{url}/open"))
    assert client.get(url).json()["stats"]["parsed"] == 0

    source = project_copy / "Core" / "control.c"
    source.write_text(source.read_text() + "\nvoid Added(void) { }\n")
    assert client.get(f"{url}/file", params={"path": "Core/control.c"}).json()["stale"] is True
    wait(client, client.post(f"{url}/open"))
    assert client.get(url).json()["stats"]["parsed"] == 1
    assert client.get(f"{url}/search", params={"q": "added"}).json()[0]["name"] == "Added"


def test_parallel_parsing_gives_the_same_result(client, project_copy, monkeypatch):
    monkeypatch.setattr(workspace_module, "PARALLEL_THRESHOLD", 1)
    job = wait(client, client.post("/api/projects/local", json={"path": str(project_copy)}))
    assert job["status"] == "done", job
    assert client.get(f"/api/projects/{job['project_id']}").json()["stats"]["parsed"] == 7


@pytest.mark.parametrize(
    ("path", "status"), [("", 400), ("relative/dir", 400), (str(FIXTURES / "missing"), 404), (__file__, 400)]
)
def test_bad_directories_are_rejected(client, path, status):
    response = client.post("/api/projects/local", json={"path": path})
    assert response.status_code == status
    assert response.json()["detail"]


def test_directory_without_sources_and_data_directory(client, tmp_path):
    (tmp_path / "empty").mkdir()
    job = wait(client, client.post("/api/projects/local", json={"path": str(tmp_path / "empty")}))
    assert job["status"] == "error"
    assert "没有找到" in job["error"]
    assert client.post("/api/projects/local", json={"path": str(tmp_path)}).status_code == 400


def test_slice_endpoint(client, firmware_id):
    params = {"function": "Core/irq.c::TIM1_IRQHandler", "depth": 1}
    url = f"/api/projects/{firmware_id}/slice"
    shallow = client.get(url, params=params).json()
    callback = shallow["root"]["children"][0]
    assert (callback["name"], callback["state"]) == ("HAL_TIM_PeriodElapsedCallback", "truncated")
    deeper = client.get(url, params={**params, "expand": callback["key"]}).json()
    assert [c["name"] for c in deeper["root"]["children"][0]["children"]] == ["Control_Step"]
    assert client.get(url, params={"function": "nope"}).status_code == 404


def test_noise_toggle_changes_slice_and_persists(client, firmware_id):
    url = f"/api/projects/{firmware_id}"
    body = {"hidden_categories": ["test", "library"]}
    assert client.put(f"{url}/noise", json=body).status_code == 200
    shown = client.get(f"{url}/slice", params={"function": "Core/irq.c::TIM1_IRQHandler"}).json()
    assert shown["root"]["children"][0]["name"] == "HAL_TIM_IRQHandler"
    wait(client, client.post(f"{url}/open"))
    assert client.get(url).json()["noise"]["settings"]["hidden_categories"] == ["test", "library"]


def test_custom_noise_rule(client, firmware_id):
    url = f"/api/projects/{firmware_id}/noise"
    rule = {"category": "boilerplate", "target": "path", "pattern": "**/control.c"}
    data = client.put(url, json={"hidden_categories": ["vendor"], "custom_rules": [rule]}).json()
    assert data["stats"]["noise_files"]["boilerplate"] == 1
    bad = {"category": "boilerplate", "target": "function", "pattern": "("}
    assert client.put(url, json={"hidden_categories": [], "custom_rules": [bad]}).status_code == 400


def test_function_context(client, firmware_id):
    params = {"id": "Core/main.c::HAL_TIM_PeriodElapsedCallback"}
    data = client.get(f"/api/projects/{firmware_id}/function", params=params).json()
    assert data["sides"] == ["isr"]
    assert [c["name"] for c in data["callers"]] == ["HAL_TIM_IRQHandler"]
    assert [c["name"] for c in data["callees"]] == ["Control_Step"]
    ticks = next(v for v in data["variables"] if v["name"] == "g_ticks")
    assert (ticks["volatile"], ticks["sides"]) == (False, {"read": ["isr", "thread"], "write": ["isr"]})
    assert data["findings"]
    detail = client.get(f"/api/projects/{firmware_id}/variable", params={"id": ticks["id"]}).json()
    assert {a["name"] for a in detail["accesses"]} == {"Report", "HAL_TIM_PeriodElapsedCallback"}


def test_directory_mixing_noise_categories_has_no_single_label(client, tmp_path):
    root = tmp_path / "mixed"
    for name in ("Drivers/a.c", "tests/test_b.c"):
        (root / "bundle" / name).parent.mkdir(parents=True)
        (root / "bundle" / name).write_text("int f(void) { return 0; }\n")
    pid = wait(client, client.post("/api/projects/local", json={"path": str(root)}))["project_id"]
    bundle = client.get(f"/api/projects/{pid}/tree").json()["dirs"][0]
    assert (bundle["name"], bundle["noise"]) == ("bundle", None)
    assert {d["name"]: d["noise"] for d in bundle["dirs"]} == {"Drivers": "vendor", "tests": "test"}


def test_file_tree_and_includes(client, firmware_id):
    url = f"/api/projects/{firmware_id}"
    tree = client.get(f"{url}/tree").json()
    assert {d["name"]: d["noise"] for d in tree["dirs"]} == {"Core": None, "Drivers": "vendor", "tests": "test"}
    view = client.get(f"{url}/file", params={"path": "Core/app.h"}).json()
    assert view["included_by"] == ["Core/control.c", "Core/irq.c", "Core/main.c"]
    edges = client.get(f"{url}/includes").json()["edges"]
    assert {(e["from"], e["to"]) for e in edges} == {(f"Core/{n}.c", "Core/app.h") for n in ("control", "irq", "main")}


@pytest.mark.parametrize("path", ["../secret.c", "C:/Windows/win.ini", "Core/../../x.c", "Core\\main.c"])
def test_files_outside_the_scan_are_not_readable(client, firmware_id, path):
    assert client.get(f"/api/projects/{firmware_id}/file", params={"path": path}).status_code == 404


def test_search_ranks_exact_matches_first(client, firmware_id):
    found = client.get(f"/api/projects/{firmware_id}/search", params={"q": "main"}).json()
    assert (found[0]["name"], found[0]["file"]) == ("main", "Core/main.c")
    assert all(item["noise"] is None for item in found)


def test_notes_round_trip(client, firmware_id, tmp_path):
    url = f"/api/projects/{firmware_id}/notes"
    body = {"file": "Core/main.c", "function": "main", "line": 15, "text": "主循环 & <入口>"}
    note = client.post(url, json=body).json()
    assert client.put(f"{url}/{note['id']}", json={"text": "改过"}).json()["text"] == "改过"
    stored = json.loads((tmp_path / "home" / "notes" / f"{firmware_id}.json").read_text(encoding="utf-8"))
    assert [(n["file"], n["function"], n["line"], n["text"]) for n in stored["notes"]] == [
        ("Core/main.c", "main", 15, "改过")
    ]
    exported = client.get(f"{url}/export").json()
    assert client.delete(f"{url}/{note['id']}").status_code == 204
    assert client.get(url).json() == []
    assert client.post(f"{url}/import", json=exported).json()["imported"] == 1
    assert client.post(f"{url}/import", json=exported).json()["imported"] == 0
    assert client.post(f"{url}/import", json={"notes": [{"id": "x"}]}).status_code == 400
    bad_ts = {"notes": [{"id": "bad", "file": "Core/main.c", "line": 1, "text": "t", "created": "NaN"}]}
    assert client.post(f"{url}/import", json=bad_ts).status_code == 400
    bad_inf = {"notes": [{"id": "bad2", "file": "Core/main.c", "line": 1, "text": "t", "updated": "Infinity"}]}
    assert client.post(f"{url}/import", json=bad_inf).status_code == 400
    assert len(client.get(url).json()) == 1
    assert client.post(url, json={**body, "file": "nope.c"}).status_code == 404


def test_delete_project_keeps_local_directory(client, project_copy):
    pid = wait(client, client.post("/api/projects/local", json={"path": str(project_copy)}))["project_id"]
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert (project_copy / "Core" / "main.c").exists()
    assert client.get("/api/projects").json() == []


def test_requests_from_other_sites_are_refused(client, firmware_id):
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 400
    refused = client.delete(f"/api/projects/{firmware_id}", headers={"origin": "https://evil.example"})
    assert refused.status_code == 403
    assert client.get("/api/nothing").status_code == 404


def test_browse_lists_directories_only(client):
    data = client.get("/api/fs", params={"path": str(FIXTURES / "firmware")}).json()
    assert [d["name"] for d in data["dirs"]] == ["Core", "Drivers", "tests"]
    assert client.get("/api/fs").json()["dirs"]
    assert client.get("/api/fs", params={"path": "relative"}).status_code == 404


def test_built_frontend_is_served(tmp_path):
    from fastapi.testclient import TestClient

    from codelens.api import create_app

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>ui</title>")
    (dist / "app.js").write_text("1")
    with TestClient(create_app(tmp_path / "home", dist), base_url="http://127.0.0.1") as served:
        assert "<title>ui</title>" in served.get("/").text
        assert served.get("/app.js").headers["content-type"].startswith("text/javascript")
        assert served.get("/api/health").json()["status"] == "ok"
