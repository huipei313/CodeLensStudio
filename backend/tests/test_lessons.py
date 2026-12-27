import json
import logging
import os
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from codelens import llm
from codelens.api import create_app

from .conftest import FIXTURES, wait
from .mock_llm import READY, TICK, MockLLM, example

SETTINGS = "/api/ai/settings"
SPEC = {"function": "Core/irq.c::TIM1_IRQHandler"}
FLOW = {"slice": SPEC, "mode": "flow"}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "APP_ENV", tmp_path / ".env")
    for name in list(os.environ):
        if name.startswith("CODELENS_AI_"):
            monkeypatch.delenv(name)


@pytest.fixture
def server():
    with MockLLM() as mock:
        thread = threading.Thread(target=mock.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield mock
        finally:
            mock.shutdown()
            thread.join()


@pytest.fixture
def url(client, firmware_id, server):
    response = client.put(SETTINGS, json={"base_url": server.base, "model": "mock", "local": True})
    assert response.json()["ready"], response.text
    return f"/api/projects/{firmware_id}/lessons"


def test_no_key_does_not_contact_service_or_interrupt_local_features(client, firmware_id, server):
    assert not client.get(SETTINGS).json()["ready"]
    assert not client.put(SETTINGS, json={"base_url": server.base, "model": "mock"}).json()["ready"]
    base = f"/api/projects/{firmware_id}"
    result = client.post(base + "/lessons", json=FLOW)
    assert result.status_code == 409 and "设置" in result.json()["detail"]
    for endpoint in (
        "/audit",
        "/notes",
        "/manuals",
        "/svd",
        "/report",
        "/slice?function=" + SPEC["function"],
    ):
        assert client.get(base + endpoint).status_code == 200
    assert not server.calls


def test_endpoint_override_does_not_inherit_an_unrelated_key(client, server, monkeypatch):
    key = secrets.token_urlsafe(32)
    llm.APP_ENV.write_text(
        f"CODELENS_AI_BASE_URL={server.base}\nCODELENS_AI_MODEL=mock\nCODELENS_AI_API_KEY={key}\n"
    )
    monkeypatch.setenv("CODELENS_AI_BASE_URL", server.base + "/other")
    assert not client.get(SETTINGS).json()["has_key"]
    monkeypatch.setenv("CODELENS_AI_API_KEY", secrets.token_urlsafe(32))
    assert client.get(SETTINGS).json()["ready"]


def test_configuration_never_moves_a_key_to_another_endpoint(client, server):
    key = secrets.token_urlsafe(32)
    llm.APP_ENV.write_text(
        f'CODELENS_AI_BASE_URL={server.base}\nCODELENS_AI_MODEL="mock"\nCODELENS_AI_API_KEY={key}\n'
    )
    initial = client.get(SETTINGS)
    assert key not in initial.text and initial.json()["has_key"]
    body = {"base_url": server.base, "model": "updated"}
    assert client.put(SETTINGS, json=body).json()["has_key"]
    assert not client.put(SETTINGS, json={**body, "base_url": server.base + "/alternate"}).json()["ready"]
    assert not client.get(SETTINGS).json()["has_key"]
    assert client.delete(SETTINGS).json()["model"] == "mock"
    assert not client.put(SETTINGS, json={**body, "api_key": ""}).json()["ready"]
    llm.APP_ENV.write_text("CODELENS_AI_BASE_URL=invalid")
    assert client.delete(SETTINGS).status_code == 400
    assert not client.get(SETTINGS).json()["ready"]
    assert client.get("/api/projects").status_code == 200


@pytest.mark.parametrize("format_name", ["json_schema", "json_object", "prompt"])
def test_wire_schema_and_minimal_payload(client, server, url, format_name):
    key = secrets.token_urlsafe(32)
    server.expected_auth = "Bearer " + key
    body = {
        "base_url": server.base + "/chat/completions",
        "api_key": key,
        "format": format_name,
        "model": "mock",
    }
    assert client.put(SETTINGS, json=body).status_code == 200
    client.post(url.replace("/lessons", "/notes"), json={**TICK, "text": "unrelated private note"})
    response = client.post(url, json=FLOW)
    assert response.status_code == 200 and not response.json()["cached"]
    ((path, sent, authorized),) = server.calls
    assert path == "/v1/chat/completions" and authorized and sent["model"] == "mock"
    if format_name == "json_schema":
        fmt = sent["response_format"]["json_schema"]
        assert fmt["strict"] and fmt["schema"]["additionalProperties"] is False
        for child in fmt["schema"]["$defs"].values():
            assert not child["additionalProperties"] and set(child["required"]) == set(child["properties"])
    else:
        assert sent.get("response_format") == (
            {"type": "json_object"} if format_name == "json_object" else None
        )
        assert "additionalProperties" in sent["messages"][0]["content"]
    source = json.loads(sent["messages"][1]["content"])["slice"]
    assert len(source["steps"]) == 4 and source["globals"]
    for private in (key, "unrelated private note", "ADC_IRQHandler", "Report", "Drivers/", str(FIXTURES)):
        assert private not in str(sent)
    assert client.post(url, json=FLOW).json()["cached"] and len(server.calls) == 1
    assert not client.post(url, json={**FLOW, "mode": "engineering"}).json()["cached"]
    assert len(server.calls) == 2


@pytest.mark.parametrize(
    "invalid",
    [
        {"file": "../Core/irq.c", "line": 8},
        {"file": "ghost.c", "line": 31},
        {**TICK, "line": 99_999},
        {**TICK, "line": 5},
        {**TICK, "line": "31"},
        {**TICK, "line": True},
        {**TICK, "other": 9},
    ],
)
def test_invalid_refs_dropped_and_retried_once(client, server, url, invalid):
    forged = example(FLOW)
    forged["sections"][0]["refs"].append(invalid)
    forged["sections"][0]["title"] = "untrusted"
    server.responses.append((200, forged))
    result = client.post(url, json=FLOW)
    assert result.status_code == 200 and "untrusted" not in result.text
    assert len(server.calls) == 2 and "untrusted" not in str(server.calls[1])
    assert client.post(url, json=FLOW).json()["cached"] and len(server.calls) == 2


@pytest.mark.parametrize(
    "bad",
    [
        "not JSON",
        {"sections": []},
        {**example(FLOW), "ignored": "extra"},
        {"sections": [{"title": "where", "detail": "see ghost.c:200", "refs": [READY]}]},
    ],
)
def test_invalid_replies_are_never_cached(client, server, url, bad):
    server.responses = [(200, bad), (200, bad)]
    assert client.post(url, json=FLOW).status_code == 502
    assert len(server.calls) == 2
    assert not client.post(url, json=FLOW).json()["cached"]
    assert len(server.calls) == 3


def test_no_hidden_source_request_or_counterfactual(client, url, server):
    query = {"slice": {**SPEC, "collapsed": ["0"]}, "mode": "why", "change": "swap", "target": TICK}
    assert client.post(url, json=query).status_code == 400
    assert client.post(url, json={**query, "code": "supplied code"}).status_code == 422
    assert not server.calls
    query["target"] = {"file": "Core/irq.c", "line": 8}
    server.responses = [(200, example(FLOW))] * 2
    assert client.post(url, json=query).status_code == 502
    assert "g_ticks" not in str(server.calls)
    for change in ("delete", "swap", "volatile", "clear"):
        result = client.post(url, json={**query, "slice": SPEC, "change": change})
        assert result.status_code == 200 and not result.json()["cached"]
        assert json.loads(server.calls[-1][1]["messages"][1]["content"])["change"] == change


def test_sqlite_survives_restart_and_model_changes(client, firmware_id, url, server, tmp_path):
    key = client.post(url, json=FLOW).json()["id"]
    with TestClient(create_app(tmp_path / "home"), base_url="http://localhost") as other:
        wait(other, other.post(f"/api/projects/{firmware_id}/open"))
        assert other.post(url, json=FLOW).json()["cached"]
        assert len(server.calls) == 1
        other.put(SETTINGS, json={"base_url": server.base, "local": True, "model": "other"})
        assert other.post(url, json=FLOW).json()["id"] != key and len(server.calls) == 2


def test_concurrent_requests_share_a_single_completion(client, url, server):
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: client.post(url, json=FLOW).json()["cached"], range(3)))
    assert sorted(results) == [False, True, True] and len(server.calls) == 1


@pytest.mark.parametrize(
    ("mode", "answers"), [("blank", ["counter += 1;", "把就绪标志设为真"]), ("trace", ["8", "1"])]
)
def test_exercise_hides_solutions_and_binds_grading_to_the_slice(client, url, server, mode, answers):
    task = {**FLOW, "mode": mode}
    response = client.post(url, json=task)
    assert response.status_code == 200, response.text
    assert not any(
        value in response.text for value in ("g_ticks++;", "expected", "reason", "g_status.ready = 1")
    )
    data = response.json()
    if mode == "blank":
        assert len(data["result"]["blanks"]) == 2
    else:
        assert "7" in data["result"]["scenario"] and len(data["result"]["checkpoints"]) == 2
    grade = url + "/grade"
    submission = {**task, "answers": answers, "lesson_id": data["id"]}
    for invalid in (
        {"lesson_id": "0" * 64},
        {"slice": {**SPEC, "collapsed": ["0"]}},
        {"answers": ["one"]},
        {"answers": [" ", ""]},
    ):
        assert client.post(grade, json={**submission, **invalid}).status_code in (400, 409, 422)
    assert len(server.calls) == 1
    server.responses.append(
        (200, {"reviews": [{"at": READY, "feedback": "wrong order", "verdict": "partial"}]})
    )
    result = client.post(grade, json=submission).json()
    assert [review["at"] for review in result["reviews"]] == [TICK, READY]
    assert all(review["verdict"] == "correct" for review in result["reviews"])
    assert ("g_ticks++;" if mode == "blank" else "g_ticks = 8") in result["solutions"][0]
    payload = server.calls[-1][1]["messages"]
    assert "逻辑等价" in payload[0]["content"] and json.loads(payload[1]["content"])["answers"] == answers
    assert client.post(grade, json=submission).json()["cached"] and len(server.calls) == 3
    assert not client.post(grade, json={**submission, "answers": ["x", "y"]}).json()["cached"]


def test_stale_ui_cannot_redirect_a_slice(client, server, url):
    assert client.post(url, json={**FLOW, "endpoint": server.base + "/old"}).status_code == 409
    assert not server.calls


def test_grading_returns_per_statement_corrections(client, server, url):
    request = {**FLOW, "mode": "blank"}
    lesson = client.post(url, json=request).json()
    feedback = {
        "reviews": [
            {"at": TICK, "verdict": "correct", "feedback": "改名后仍累加一次。"},
            {"at": READY, "verdict": "incorrect", "feedback": "回调要置位通知主循环，清零会丢失通知。"},
        ]
    }
    server.responses.append((200, feedback))
    response = client.post(
        url + "/grade",
        json={**request, "lesson_id": lesson["id"], "answers": ["variable += 1;", "清零就绪标志"]},
    )
    assert response.json()["reviews"] == feedback["reviews"]


def test_prevent_blank_leaks_and_duplicate_locations(client, url, server):
    malformed = example({"mode": "blank"})
    malformed["blanks"][0]["hint"] = "原文 g_ticks++;"
    duplicate = example({"mode": "blank"})["blanks"][0]
    server.responses = [(200, malformed), (200, {"blanks": [duplicate, duplicate]})]
    assert client.post(url, json={**FLOW, "mode": "blank"}).status_code == 502


def test_key_never_reflected_logged_or_cached(client, server, url, caplog, capsys, tmp_path):
    caplog.set_level(logging.DEBUG)
    key = secrets.token_urlsafe(36)
    body = {"api_key": key, "base_url": server.base, "model": "mock"}
    server.expected_auth = "Bearer " + key
    responses = [client.put(SETTINGS, json=body), client.get(SETTINGS)]
    for invalid in (
        {"api_key": [key]},
        {"unknown": key},
        {"model": key},
        {"base_url": server.base + "?key=" + key},
        {"base_url": "http://" + key + "@localhost/v1"},
        {"base_url": "http://example.invalid", "local": True, "api_key": ""},
    ):
        res = client.put(SETTINGS, json={**body, **invalid})
        assert res.status_code in (400, 422)
        responses.append(res)
    echo = example(FLOW)
    echo["sections"][0]["detail"] = "Bearer " + key
    for status, reply in [
        (401, {"message": key}),
        (500, {"debug": key}),
        (307, {"location": key}),
        (200, echo),
    ]:
        server.responses.append((status, reply))
        response = client.post(url, json=FLOW)
        assert response.status_code == 502
        responses.append(response)
    assert len(server.calls) == 4 and all(call[2] for call in server.calls)
    responses.extend([client.post(url, json=FLOW), client.get(url.replace("lessons", "report"))])
    captured = capsys.readouterr()
    assert key not in caplog.text + captured.out + captured.err
    for response in responses:
        assert key not in response.text + str(response.headers)
    for path in (tmp_path / "home").glob("codelens.db*"):
        assert key.encode() not in path.read_bytes()


def test_markdown_json_code_fence_is_accepted(client, server, url):
    fenced = "```json\n" + json.dumps(example(FLOW), ensure_ascii=False) + "\n```"
    server.responses = [(200, fenced)]
    response = client.post(url, json=FLOW)
    assert response.status_code == 200
    assert response.json()["result"]["sections"]
