"""Slice-bound tutoring, validated SQLite cache and delayed answer checks."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from typing import Literal

from fastapi import FastAPI, Request
from pydantic import Field

from . import llm
from .errors import CodeLensError
from .lesson_context import SliceSpec, build_context
from .lesson_schema import (
    INSTRUCTIONS,
    SCHEMAS,
    SYSTEM,
    Blanks,
    Change,
    Mode,
    Ref,
    Strict,
    Text,
    Trace,
    source_map,
    validate,
)
from .store import Store
from .workspace import Studio


class LessonRequest(Strict):
    slice: SliceSpec
    mode: Mode
    endpoint: str | None = Field(default=None, max_length=1500)
    target: Ref | None = None
    change: Change | None = None


class Submission(Strict):
    slice: SliceSpec
    mode: Literal["blank", "trace"]
    lesson_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    answers: list[Text] = Field(min_length=1, max_length=6)


_JSON_FENCE = re.compile(r"^```(?:json)?\s*([\s\S]*?)\s*```$", re.IGNORECASE)


def _json(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Lesson:
    def __init__(self, store: Store, settings: llm.Settings, pid: str, context: dict):
        self.store = store
        self.settings = settings
        self.pid = pid
        self.context = context
        self.lines = source_map(context)

    def task(self, mode: str, **details) -> tuple[str, list[dict]]:
        schema = SCHEMAS[mode].model_json_schema()
        instruction = SYSTEM + INSTRUCTIONS[mode]
        if self.settings.format != "json_schema":
            instruction += _json(schema)
        user = _json({"mode": mode, "slice": self.context, **details})
        if self.settings.key and _json(self.settings.key)[1:-1] in user:
            raise CodeLensError("检测到凭据，已停止发送。请检查选中代码和作答。")
        messages = [{"role": "system", "content": instruction}, {"role": "user", "content": user}]
        fingerprint = _json(
            [self.pid, self.settings.base_url, self.settings.model, self.settings.format, schema, messages]
        )
        return hashlib.sha256(fingerprint.encode()).hexdigest(), messages

    def parse(self, mode: str, raw: str, target=None, exercise=None) -> Strict:
        text = raw.strip()
        if fenced := _JSON_FENCE.fullmatch(text):
            text = fenced.group(1)
        result = SCHEMAS[mode].model_validate_json(text)
        if self.settings.key and _json(self.settings.key)[1:-1] in result.model_dump_json():
            raise CodeLensError("模型返回了敏感内容，已丢弃。", 502)
        validate(result, self.lines, target, exercise)
        return result

    def lookup(self, key: str, mode: str, target=None, exercise=None) -> Strict | None:
        with self.store.transaction() as db:
            row = db.execute("SELECT result FROM lessons WHERE id=? AND pid=?", (key, self.pid)).fetchone()
        if row:
            try:
                return self.parse(mode, row["result"], target, exercise)
            except ValueError:
                with self.store.transaction() as db:
                    db.execute("DELETE FROM lessons WHERE id=?", (key,))
        return None

    def run(self, locks: list, mode: str, target: Ref | None = None, exercise=None, **details):
        if target:
            details["target"] = target.model_dump()
        if exercise:
            details["exercise"] = exercise.model_dump()
        key, messages = self.task(mode, **details)
        with locks[int(key[:2], 16) % len(locks)]:
            if result := self.lookup(key, mode, target, exercise):
                return key, result, True
            for attempt in range(2):
                raw = llm.complete(self.settings, messages, SCHEMAS[mode].model_json_schema())
                try:
                    result = self.parse(mode, raw, target, exercise)
                except ValueError:
                    if attempt:
                        raise CodeLensError(
                            "模型的结构或引用两次校验未通过，已丢弃结果。请缩小切片或更换模型。", 502
                        ) from None
                    messages[0]["content"] += (
                        "上次结果校验未通过。请重新生成完整 JSON，逐项核对字段、顺序、文件和非空行，正文不写位置。"
                    )
                    continue
                with self.store.transaction() as db:
                    db.execute(
                        "INSERT OR REPLACE INTO lessons VALUES (?,?,?)",
                        (key, self.pid, result.model_dump_json()),
                    )
                return key, result, False


def register(app: FastAPI, studio: Studio, store: Store) -> None:
    preferences = llm.Preferences(store.home)
    locks = [threading.Lock() for _ in range(32)]
    with store.transaction() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS lessons (id TEXT PRIMARY KEY, pid TEXT NOT NULL, result TEXT NOT NULL)"
        )

    @app.get("/api/ai/settings")
    def settings(request: Request) -> dict:
        try:
            return {**preferences.read().public(), "editable": request.state.local}
        except CodeLensError as error:
            return {**llm.Settings().public(), "editable": request.state.local, "error": error.message}

    @app.put("/api/ai/settings")
    def save(body: llm.Settings) -> dict:
        return {**preferences.save(body).public(), "editable": True}

    @app.delete("/api/ai/settings")
    def reset() -> dict:
        return {**preferences.reset().public(), "editable": True}

    def prepare(pid: str, spec: SliceSpec) -> Lesson:
        workspace = studio.workspace(pid)
        config = preferences.read()
        if not config.public()["ready"]:
            raise CodeLensError("请在 AI 设置中填写端点、模型和密钥，或启用本机免密模式。", 409)
        return Lesson(store, config, pid, build_context(workspace, store, spec))

    @app.post("/api/projects/{pid}/lessons")
    def generate(pid: str, body: LessonRequest) -> dict:
        lesson = prepare(pid, body.slice)
        if body.endpoint is not None and body.endpoint != lesson.settings.base_url:
            raise CodeLensError("服务端模型地址已更改，请刷新页面核对后再发送。", 409)
        details = {}
        if body.mode == "why":
            if not body.change or not body.target or (body.target.file, body.target.line) not in lesson.lines:
                raise CodeLensError("请在当前展开的切片中选择具体语句和改动。")
            details = {"target": body.target, "change": body.change}
        elif body.target or body.change:
            raise CodeLensError("仅反事实推演可以指定改动。")
        key, result, cached = lesson.run(locks, body.mode, **details)
        if isinstance(result, Trace):
            data = result.model_dump(exclude={"checkpoints": {"__all__": {"reason", "expected"}}})
        else:
            data = result.model_dump()
        return {"id": key, "cached": cached, "result": data}

    @app.post("/api/projects/{pid}/lessons/grade")
    def grade(pid: str, body: Submission) -> dict:
        lesson = prepare(pid, body.slice)
        key, _ = lesson.task(body.mode)
        exercise = lesson.lookup(key, body.mode) if key == body.lesson_id else None
        if not isinstance(exercise, (Trace, Blanks)):
            raise CodeLensError("题目、切片或模型已变化，请重新出题。", 409)
        if isinstance(exercise, Blanks):
            solutions = [lesson.lines[b.at.file, b.at.line].strip() for b in exercise.blanks]
        else:
            solutions = [f"{p.variable} = {p.expected}。{p.reason}" for p in exercise.checkpoints]
        if len(body.answers) != len(solutions):
            raise CodeLensError("请逐项填写后再核对。")
        _, review, cached = lesson.run(locks, "grade", exercise=exercise, answers=body.answers)
        return {"cached": cached, "reviews": review.model_dump()["reviews"], "solutions": solutions}
