"""The opt-in raw capture archive: off by default; with NEST_CAPTURE_ARCHIVE_DIR set, every page
POSTed to /capture is also kept whole (what `open_links.py replay` sends to another Nest)."""
import json

import pytest
from fastapi.testclient import TestClient

from nest import config


@pytest.fixture
def client():
    from conftest import safe_unlink_db
    safe_unlink_db(config.DB_PATH)
    from nest.web.app import app

    with TestClient(app) as c:
        yield c


PAGE = {"url": "https://streeteasy.com/building/1-test-street-hoboken/2a", "title": "1 Test Street #2A",
        "kind": "auto", "html": "<html><body>a listing page</body></html>"}


def test_off_by_default(client, tmp_path, monkeypatch):
    monkeypatch.delenv("NEST_CAPTURE_ARCHIVE_DIR", raising=False)
    assert client.post("/capture", json=PAGE).status_code == 200
    assert not any(tmp_path.iterdir())


def test_on_keeps_each_capture_whole(client, tmp_path, monkeypatch):
    monkeypatch.setenv("NEST_CAPTURE_ARCHIVE_DIR", str(tmp_path / "arch"))
    assert client.post("/capture", json=PAGE).status_code == 200
    files = list((tmp_path / "arch").glob("*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["url"] == PAGE["url"] and saved["html"] == PAGE["html"] and saved["title"] == PAGE["title"]
    assert saved["captured_at"] and "dataset" in saved


def test_a_broken_archive_never_breaks_the_capture(client, tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("NEST_CAPTURE_ARCHIVE_DIR", str(blocker / "arch"))   # cannot be created
    assert client.post("/capture", json=PAGE).json()["ok"] is True
