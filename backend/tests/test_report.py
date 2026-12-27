from urllib.parse import quote

from .conftest import FIXTURES, wait


def test_markdown_contains_notes_anchors_audit_without_private_paths(client, firmware_id):
    base = f"/api/projects/{firmware_id}"
    source = {"file": "Core/main.c", "line": 31}
    note = {
        "function": "callback",
        "text": "切片精读 · 计数器\n<script>外来文本</script>\n![x](bad)",
        **source,
    }
    assert client.post(base + "/notes", json=note).status_code == 201
    manual = client.post(
        base + "/manuals?name=manual.pdf", content=(FIXTURES / "m2" / "manual.pdf").read_bytes()
    ).json()
    assert (
        client.post(
            base + "/manuals/anchors",
            json={**source, "manual": manual["id"], "page": 2, "rect": None, "excerpt": "触发时序"},
        ).status_code
        == 201
    )
    response = client.get(base + "/report")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/markdown")
    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''firmware-" + quote("学习报告.md")
    )
    for term in (
        "执行切片精读笔记",
        "切片精读 · 计数器",
        "Core/main.c:31",
        "manual.pdf 第 2 页",
        "触发时序",
        "安全审计发现",
        "isr-unsafe-call",
        "shared-missing-volatile",
    ):
        assert term in response.text
    for term in (str(FIXTURES), "![x](bad)", "<script>", "file://", "void TIM1_IRQHandler"):
        assert term not in response.text
    other = wait(client, client.post("/api/projects/local", json={"path": str(FIXTURES / "pyapp")}))[
        "project_id"
    ]
    empty = client.get(f"/api/projects/{other}/report").text
    assert (
        "暂无精读笔记" in empty
        and "暂无手册锚点" in empty
        and "计数器" not in empty
        and "manual.pdf" not in empty
    )
    assert client.get("/api/projects/unknown/report").status_code == 404
