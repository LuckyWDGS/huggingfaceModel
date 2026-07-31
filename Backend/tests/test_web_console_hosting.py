from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.config import Settings


def _settings(tmp_path: Path, dist: Path) -> Settings:
    return Settings(
        model_id="test/model",
        voice_store=str(tmp_path / "voices"),
        voice_store_enabled=False,
        web_console_enabled=True,
        web_console_dist=str(dist),
        max_pending_segments=2,
        max_global_jobs=4,
    )


def test_built_console_is_served_without_shadowing_api(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><title>Qwen TTS 控制台</title><div id='app'></div>",
        encoding="utf-8",
    )
    (assets / "app.js").write_text("window.webConsoleLoaded=true", encoding="utf-8")

    with TestClient(
        create_app(adapter=FakeAdapter(), settings=_settings(tmp_path, dist))
    ) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "Qwen TTS 控制台" in page.text
        assert client.get("/assets/app.js").status_code == 200
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["live"] is True
        assert client.get("/v1/voices").json() == {"count": 0, "voices": []}


def test_missing_console_build_does_not_break_api(tmp_path: Path) -> None:
    missing = tmp_path / "missing-dist"
    with TestClient(
        create_app(adapter=FakeAdapter(), settings=_settings(tmp_path, missing))
    ) as client:
        assert client.get("/").status_code == 404
        assert client.get("/health").status_code == 200
