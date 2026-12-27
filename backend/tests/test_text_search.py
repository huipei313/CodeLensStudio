import sys

import pytest

from codelens import text_search

from .conftest import wait


def find(client, pid, q, **options):
    return client.get(f"/api/projects/{pid}/text", params={"q": q, **options})


def lines(body):
    return [(f["path"], row["line"]) for f in body["files"] for row in f["lines"]]


@pytest.fixture
def project(client, tmp_path):
    root = tmp_path / "work"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.c").write_bytes(b"int Count;\r\nint counter;\r\n\x0cint discount; // count count\r\n")
    (root / "src" / "b.h").write_bytes("// 中文计数 count\n#define LIMIT (1+2)\n".encode("gb18030"))
    (root / "tool.py").write_text("count = 1\n", encoding="utf-8")
    job = wait(client, client.post("/api/projects/local", json={"path": str(root)}))
    return job["project_id"], root


def test_plain_text_ignores_case_and_keeps_line_numbers(client, project):
    pid, _ = project
    body = find(client, pid, "count").json()
    assert lines(body) == [
        ("src/a.c", 1), ("src/a.c", 2), ("src/a.c", 3), ("src/b.h", 1), ("tool.py", 1),
    ]  # fmt: skip
    assert body["count"] == 5 and body["searched"] == 3 and not body["truncated"]
    # A form feed is a line break for str.splitlines but not for the editor.
    assert body["files"][0]["lines"][2]["parts"][1::2] == ["count"] * 3
    assert lines(find(client, pid, "(1+2)").json()) == [("src/b.h", 2)]
    assert lines(find(client, pid, "计数").json()) == [("src/b.h", 1)]


def test_case_word_and_path_filters(client, project):
    pid, _ = project
    assert lines(find(client, pid, "Count", case=True).json()) == [("src/a.c", 1)]
    assert lines(find(client, pid, "count", word=True, include="*.c").json()) == [("src/a.c", 1), ("src/a.c", 3)]
    assert lines(find(client, pid, "count", include="tool, *.h").json()) == [("src/b.h", 1), ("tool.py", 1)]
    assert find(client, pid, "count", include="missing/").json()["files"] == []


def test_regular_expression_runs_per_line(client, project):
    pid, _ = project
    assert lines(find(client, pid, r"^int \w+;$", regex=True).json()) == [("src/a.c", 1), ("src/a.c", 2)]
    assert find(client, pid, r"x*", regex=True).json()["count"] == 0
    response = find(client, pid, "(", regex=True)
    assert response.status_code == 400 and "正则" in response.json()["detail"]


def test_runaway_expression_is_stopped(tmp_path):
    (tmp_path / "a.c").write_text("a" * 60 + "!\n", encoding="utf-8")
    with pytest.raises(text_search.CodeLensError) as error:
        text_search.search(str(tmp_path), ["a.c"], r"(a+)+$", regex=True, seconds=0.5)
    assert error.value.status == 408


def test_invalid_queries_and_limits(client, project, monkeypatch, tmp_path):
    pid, root = project
    assert find(client, pid, "  ").status_code == 400
    assert find(client, pid, "a\nb").status_code == 400
    assert find(client, pid, "x" * 301).status_code == 422
    body = text_search.search(str(root), ["src/a.c", "gone.c", "tool.py"], "count", limit=2)
    assert body["count"] == 2 and body["truncated"]
    body = text_search.search(str(root), ["gone.c", "tool.py"], "count")
    assert body["unreadable"] == 1 and body["count"] == 1
    long = tmp_path / "long.c"
    long.write_text("x" * 5000 + "needle" + "y" * 5000, encoding="utf-8")
    [line] = text_search.search(str(tmp_path), ["long.c"], "needle")["files"][0]["lines"]
    assert line["parts"][1] == "needle" and len("".join(line["parts"])) < 300
    assert line["parts"][0].startswith("…") and line["parts"][-1].endswith("…")


def test_hidden_boilerplate_is_not_searched(client, firmware_id):
    hidden = find(client, firmware_id, "HAL_").json()
    assert hidden["hidden_files"] > 0
    assert not any("Drivers/" in f["path"] for f in hidden["files"])
    settings = client.get(f"/api/projects/{firmware_id}").json()["noise"]["settings"]
    client.put(f"/api/projects/{firmware_id}/noise", json={**settings, "hidden_categories": []})
    shown = find(client, firmware_id, "HAL_").json()
    assert shown["hidden_files"] == 0 and any("Drivers/" in f["path"] for f in shown["files"])


def test_child_process_has_no_credentials(tmp_path, monkeypatch):
    (tmp_path / "a.c").write_text("int a;\n", encoding="utf-8")
    monkeypatch.setenv("CODELENS_AI_API_KEY", "not-a-real-credential")
    run = text_search.subprocess.run

    def check(command, **options):
        assert command[0] == sys.executable and "CODELENS_AI_API_KEY" not in options["env"]
        return run(command, **options)

    monkeypatch.setattr(text_search.subprocess, "run", check)
    assert text_search.search(str(tmp_path), ["a.c"], r"int\s", regex=True)["count"] == 1


def test_per_line_deadline_truncates_large_file(tmp_path, monkeypatch):
    (tmp_path / "big.c").write_text(("int alpha;\n" * 600), encoding="utf-8")
    ticks = iter([0.0, 0.0, 10.0])
    monkeypatch.setattr(text_search.time, "monotonic", lambda: next(ticks, 10.0))
    body = text_search.search(str(tmp_path), ["big.c"], "alpha", seconds=1.0)
    assert body["truncated"] and body["count"] == 255


def test_malformed_regex_child_output_returns_500(tmp_path, monkeypatch):
    (tmp_path / "a.c").write_text("int a;\n", encoding="utf-8")
    monkeypatch.setattr(
        text_search.subprocess,
        "run",
        lambda *_a, **_k: text_search.subprocess.CompletedProcess([], 0, b"not-json"),
    )
    with pytest.raises(text_search.CodeLensError) as error:
        text_search.search(str(tmp_path), ["a.c"], r"int", regex=True)
    assert error.value.status == 500
