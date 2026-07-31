from __future__ import annotations

import io
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.config import Settings
from qwen_tts_backend.worker import VoiceRegistry


MISSING_VOICE_DETAIL = {
    "code": "voice_not_found",
    "message": "The requested voice is not registered.",
    "retryable": False,
}


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\x00\x00" * 2400)
    return output.getvalue()


def _register(client: TestClient, voice_id: str) -> None:
    response = client.post(
        "/v1/voices",
        data={
            "voice_id": voice_id,
            "reference_text": "这是经过授权的准确参考文本。",
        },
        files={
            "reference_audio": (
                "authorized-reference.wav",
                _wav_bytes(),
                "audio/wav",
            )
        },
    )
    assert response.status_code == 201, response.text


def _persistent_settings(store: Path) -> Settings:
    return Settings(
        model_id="test/fake-qwen",
        max_pending_segments=2,
        max_global_jobs=8,
        voice_store_enabled=True,
        voice_store=str(store),
    )


def test_registry_query_and_delete_do_not_change_other_lru_positions() -> None:
    voices = VoiceRegistry(max_entries=3)
    voices.put("first", {"id": 1})
    voices.put("second", {"id": 2})
    voices.put("third", {"id": 3})

    assert voices.lookup("second") == {"id": 2}
    assert voices.voice_ids() == ("first", "second", "third")
    assert voices.delete("second") == {"id": 2}
    assert voices.voice_ids() == ("first", "third")


def test_detail_and_delete_work_when_persistence_is_disabled(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client, "memory-only")

        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "memory-only"}],
        }
        assert client.get("/v1/voices/memory-only").json() == {
            "voice_id": "memory-only",
            "created_at": None,
            "updated_at": None,
            "persisted": False,
        }
        deleted = client.delete("/v1/voices/memory-only")
        assert deleted.status_code == 204
        assert deleted.content == b""
        assert client.get("/v1/voices").json() == {"count": 0, "voices": []}


def test_missing_detail_and_delete_have_stable_404(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        for method in (client.get, client.delete):
            response = method("/v1/voices/absent")
            assert response.status_code == 404
            assert response.json() == {"detail": MISSING_VOICE_DETAIL}


def test_detail_query_does_not_refresh_voice_lru(settings: Settings) -> None:
    settings.max_cached_voices = 2
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client, "first")
        _register(client, "second")
        assert client.get("/v1/voices/first").status_code == 200

        _register(client, "third")
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "second"}, {"voice_id": "third"}],
        }


def test_persisted_detail_is_safe_and_delete_survives_restart(tmp_path: Path) -> None:
    store = tmp_path / "private-voice-store"
    settings = _persistent_settings(store)

    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client, "narrator")
        listing = client.get("/v1/voices")
        assert listing.json() == {
            "count": 1,
            "voices": [{"voice_id": "narrator"}],
        }

        response = client.get("/v1/voices/narrator")
        assert response.status_code == 200
        detail = response.json()
        assert set(detail) == {
            "voice_id",
            "created_at",
            "updated_at",
            "persisted",
        }
        assert detail["voice_id"] == "narrator"
        assert detail["persisted"] is True
        assert isinstance(detail["created_at"], str)
        assert isinstance(detail["updated_at"], str)

        exposed = (listing.text + response.text).lower()
        for forbidden in (
            "prompt",
            "transcript",
            "reference_audio",
            "prompt_sha256",
            str(store).lower(),
        ):
            assert forbidden not in exposed

        stored_files = list(store.glob("*.voice.pt"))
        assert len(stored_files) == 1
        assert client.delete("/v1/voices/narrator").status_code == 204
        assert list(store.glob("*.voice.pt")) == []

    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as restarted:
        assert restarted.get("/v1/voices").json() == {"count": 0, "voices": []}
        assert restarted.get("/v1/voices/narrator").status_code == 404


def test_delete_store_failure_keeps_memory_and_hides_exception(
    tmp_path: Path,
) -> None:
    store = tmp_path / "sensitive" / "voice-store"
    settings = _persistent_settings(store)
    app = create_app(adapter=FakeAdapter(), settings=settings)

    with TestClient(app) as client:
        _register(client, "keeper")
        stored_file = store / "keeper.voice.pt"
        assert stored_file.is_file()

        sensitive_error = f"permission denied: {stored_file}"

        def fail_delete(_voice_id: str) -> bool:
            raise OSError(sensitive_error)

        app.state.voice_store.delete = fail_delete
        response = client.delete("/v1/voices/keeper")

        assert response.status_code == 503
        assert response.json() == {
            "detail": {
                "code": "voice_delete_failed",
                "message": "The voice could not be deleted from persistent storage.",
                "retryable": True,
            }
        }
        assert str(stored_file) not in response.text
        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "keeper"}],
        }
        assert stored_file.is_file()
