import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codelens.api import create_app

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "home", tmp_path / "dist"), base_url="http://127.0.0.1") as test_client:
        yield test_client


@pytest.fixture
def project_copy(tmp_path):
    target = tmp_path / "work" / "firmware"
    shutil.copytree(FIXTURES / "firmware", target)
    return target


def wait(client, response) -> dict:
    assert response.status_code == 202, response.text
    job = response.json()
    deadline = time.monotonic() + 60
    while job["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        job = client.get(f"/api/jobs/{job['id']}").json()
    return job


@pytest.fixture
def firmware_id(client):
    job = wait(client, client.post("/api/projects/local", json={"path": str(FIXTURES / "firmware")}))
    assert job["status"] == "done", job
    return job["project_id"]
