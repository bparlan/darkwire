"""M32S1: the image routes (operator origin)."""

from __future__ import annotations

import base64
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from autonomedia.core.database import (
    close_connection,
    get_media,
    init_db,
    save_content,
    store_idea,
)
from autonomedia.web.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    close_connection()
    monkeypatch.setenv("AUTONOMEDIA_DB_PATH", str(tmp_path / "api.db"))
    init_db()
    try:
        yield TestClient(app)
    finally:
        close_connection()


def _png() -> str:
    out = io.BytesIO()
    Image.new("RGB", (30, 20), (10, 120, 10)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def test_attach_alt_file_approve_and_detach(client):
    idea = store_idea("Photo", "Body.", ["mastodon"])
    attached = client.post(
        f"/api/ideas/{idea}/media", json={"filename": "g.png", "data_base64": _png()}
    )
    assert attached.status_code == 200, attached.text
    media = attached.json()["media"]
    assert media["mime"] == "image/png" and "path" not in media

    shown = client.get(f"/api/media/{media['id']}").json()
    assert shown["media"]["width"] == 30 and shown["ai_alt"] is False
    file = client.get(f"/api/media/{media['id']}/file")
    assert file.status_code == 200 and file.headers["content-type"] == "image/png"

    content = save_content(idea, "mastodon", "With a picture.")["id"]
    refused = client.post(f"/api/contents/{content}/approve")
    assert refused.status_code == 409 and "alt text" in refused.text

    saved = client.put(
        f"/api/media/{media['id']}/alt", json={"alt_text": "A green box."}
    )
    assert saved.status_code == 200
    assert client.post(f"/api/contents/{content}/approve").status_code == 200

    review = client.get("/api/review").json()
    assert all(item["id"] != content for item in review["items"])

    assert client.delete(f"/api/ideas/{idea}/media").status_code == 200
    assert get_media(media["id"]) is not None  # the file stays for its drafts


def test_refusals(client):
    idea = store_idea("Photo", "Body.", ["mastodon"])
    bad = client.post(f"/api/ideas/{idea}/media", json={"data_base64": "!!!"})
    assert bad.status_code == 422
    text = base64.b64encode(b"hello").decode()
    assert (
        client.post(f"/api/ideas/{idea}/media", json={"data_base64": text}).status_code
        == 422
    )
    assert (
        client.post("/api/ideas/nope/media", json={"data_base64": _png()}).status_code
        == 404
    )
    assert client.get("/api/media/nope").status_code == 404
    assert client.get("/api/media/nope/file").status_code == 404
    media = client.post(f"/api/ideas/{idea}/media", json={"data_base64": _png()}).json()
    drafted = client.post(f"/api/media/{media['media']['id']}/alt/draft")
    assert drafted.status_code == 403
