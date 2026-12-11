import os
import tempfile

os.environ["PRINTWATCH_DATA"] = tempfile.mkdtemp(prefix="printwatch-test-")
os.environ["PRINTWATCH_CREDENTIAL_BACKEND"] = "file"

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app
from app.service import Monitor


@pytest.fixture
def client(monkeypatch, tmp_path):
    import app.config as config
    import app.store as store
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr("app.main.DATA", tmp_path)
    monkeypatch.setattr(Monitor, "launch", lambda self: None)
    with TestClient(app) as http:
        http.app.state.monitor.detector.status = "ready"
        yield http


@pytest.fixture
def headers():
    return {"X-Printwatch-Request": "1"}
