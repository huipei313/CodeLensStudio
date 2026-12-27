"""Project reading notes, source anchors and audit evidence as portable Markdown."""

from __future__ import annotations

import html
import re

from fastapi import FastAPI, Response

from .store import Store
from .views import attachment
from .workspace import Studio


def _plain(text: str) -> str:
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", html.escape(" ".join(text.split()), quote=False))


def _location(item: dict) -> str:
    return f"{_plain(item['file'])}:{item['line']}"


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    @app.get("/api/projects/{pid}/report")
    def export(pid: str) -> Response:
        workspace = studio.workspace(pid)
        notes = store.notes(pid)
        findings = workspace.audit()["findings"]
        with store.transaction() as db:
            anchors = db.execute(
                "SELECT a.file, a.line, a.page, a.excerpt, m.name FROM anchors a "
                "JOIN manuals m ON m.pid=a.pid AND m.id=a.manual WHERE a.pid=? "
                "ORDER BY a.file, a.line, m.name, a.page",
                (pid,),
            ).fetchall()
        rows = [f"# {_plain(workspace.project['name'])} 技术学习报告", "", "## 执行切片精读笔记", ""]
        if not notes:
            rows.extend(["暂无精读笔记。", ""])
        for note in notes:
            rows.extend(
                [
                    f"### {_plain(note['function'])} · {_location(note)}"
                    if note["function"]
                    else f"### {_location(note)}",
                    "",
                ]
            )
            rows.extend("> " + _plain(line) for line in note["text"].splitlines())
            rows.append("")
        rows.extend(["## 手册锚点", ""])
        if not anchors:
            rows.append("暂无手册锚点。")
        for anchor in anchors:
            rows.append(
                f"- {_location(anchor)} ↔ {_plain(anchor['name'])} 第 {anchor['page']} 页"
                + (f"　{_plain(anchor['excerpt'])}" if anchor["excerpt"] else "")
            )
        rows.extend(["", "## 安全审计发现", "", "静态分析结果需结合运行条件和实际时序核实。", ""])
        levels = {"high": "高", "medium": "中", "low": "低"}
        if not findings:
            rows.append("本次未发现匹配规则的问题。")
        for item in findings:
            inferred = "（含推断）" if item["inferred"] else ""
            rows.extend(
                [
                    f"### {levels[item['severity']]}风险 · {_plain(item['title'])}{inferred}",
                    "",
                    f"{_location(item)}　`{item['rule']}`",
                    "",
                    _plain(item["message"]),
                    "",
                ]
            )
            if item.get("chain"):
                rows.extend([" → ".join(_plain(step["name"]) for step in item["chain"]), ""])
            rows.extend([f"**建议**　{_plain(item['suggestion'])}", ""])
        return Response(
            "\n".join(rows).rstrip() + "\n",
            media_type="text/markdown",
            headers={
                **attachment(workspace.project, "学习报告.md"),
                "X-Content-Type-Options": "nosniff",
            },
        )
