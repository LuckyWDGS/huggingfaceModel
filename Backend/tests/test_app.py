from __future__ import annotations

import io
import wave

from fastapi.testclient import TestClient

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.config import Settings
from qwen_tts_backend.model import QwenTTSAdapter


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\x00\x00" * 2400)
    return output.getvalue()


def _register(client: TestClient, voice_id: str = "npc_01") -> None:
    response = client.post(
        "/v1/voices",
        data={"voice_id": voice_id, "reference_text": "授权参考声音。"},
        files={"reference_audio": ("reference.wav", _wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 201, response.text


def test_health_and_http_wav_fallback(settings: Settings) -> None:
    adapter = FakeAdapter(sample_count=100)
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        health = client.get("/health").json()
        assert health["live"] is True
        assert health["ready"] is True
        assert health["audio"] == {
            "format": "pcm_s16le",
            "sample_rate": 24000,
            "channels": 1,
            "bits_per_sample": 16,
        }
        _register(client)
        response = client.post(
            "/v1/tts",
            json={"voice_id": "npc_01", "text": "你好。", "language": "Chinese"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/wav"
        assert float(response.headers["x-tts-elapsed-ms"]) >= 0
        assert response.content.startswith(b"RIFF")
        assert len(adapter.voice_calls) == 1
        assert adapter.synthesis_calls[0][0] == "你好。"


def test_voice_upload_validation_and_missing_voice(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        bad = client.post(
            "/v1/voices",
            data={"voice_id": "npc", "reference_text": "text"},
            files={"reference_audio": ("bad.wav", b"not wav", "audio/wav")},
        )
        assert bad.status_code == 422
        assert bad.json()["detail"]["code"] == "invalid_reference_audio"
        missing = client.post("/v1/tts", json={"voice_id": "absent", "text": "hello"})
        assert missing.status_code == 404
        assert missing.json()["detail"]["code"] == "voice_not_found"


def test_voice_cache_is_bounded_lru(reference_audio, settings: Settings) -> None:
    settings.max_cached_voices = 1
    adapter = FakeAdapter()
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        _register(client, "first")
        _register(client, "second")
        response = client.post("/v1/tts", json={"voice_id": "first", "text": "gone"})
        assert response.status_code == 404
        assert client.get("/health").json()["voices_cached"] == 1


def test_voice_list_tracks_overwrite_and_lru_eviction(settings: Settings) -> None:
    settings.max_cached_voices = 2
    adapter = FakeAdapter()
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        assert client.get("/v1/voices").json() == {"count": 0, "voices": []}

        _register(client, "first")
        _register(client, "second")
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "first"}, {"voice_id": "second"}],
        }

        # Re-registering replaces the prompt and makes the ID most-recently used
        # without creating a duplicate catalog entry.
        _register(client, "first")
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "second"}, {"voice_id": "first"}],
        }

        # Adding a third voice evicts the least-recently used ID (second).
        _register(client, "third")
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "first"}, {"voice_id": "third"}],
        }
        assert len(adapter.voice_calls) == 4


def test_runtime_default_is_real_qwen_adapter() -> None:
    assert isinstance(create_app().state.adapter, QwenTTSAdapter)


def test_http_text_enforces_utf8_bytes(settings: Settings) -> None:
    settings.max_segment_utf8_bytes = 8
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client)
        response = client.post("/v1/tts", json={"voice_id": "npc_01", "text": "😀😀😀"})
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "text_too_long"
