from __future__ import annotations

import io
import json
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

torch = pytest.importorskip("torch")

from qwen_tts_backend.app import create_app
from qwen_tts_backend.config import Settings
from qwen_tts_backend.model import AdapterStatus, AudioResult
from qwen_tts_backend.model_store import _write_completion_marker


class PersistentFakeAdapter:
    model_id = "test/persistent-qwen"

    def __init__(self) -> None:
        self.prompt_revision = 0
        self.reference_paths: list[str] = []

    def status(self) -> AdapterStatus:
        return AdapterStatus("ready", "Persistence test adapter.", self.model_id)

    def create_voice_prompt(self, reference_audio_path: str, reference_text: str):
        self.prompt_revision += 1
        self.reference_paths.append(reference_audio_path)
        return {
            "embedding": torch.tensor([self.prompt_revision, len(reference_text)], dtype=torch.float32),
            "flags": [True, None, "safe"],
        }

    def synthesize(self, text: str, language: str, voice_prompt) -> AudioResult:
        return AudioResult(np.zeros(8, dtype=np.float32), 24000)


def _wav() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\0\0" * 1000)
    return output.getvalue()


def _register(client: TestClient, voice_id: str) -> None:
    response = client.post(
        "/v1/voices",
        data={"voice_id": voice_id, "reference_text": f"reference {voice_id}"},
        files={"reference_audio": ("reference.wav", _wav(), "audio/wav")},
    )
    assert response.status_code == 201, response.text


def _settings(store: Path, *, capacity: int = 4, model_id: str = "test/model-v1") -> Settings:
    return Settings(
        model_id=model_id,
        voice_store=str(store),
        voice_store_enabled=True,
        max_cached_voices=capacity,
        max_pending_segments=2,
        max_global_jobs=4,
    )


def test_registration_survives_restart_without_reference_wav(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    settings = _settings(store)
    adapter = PersistentFakeAdapter()
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        _register(client, "npc")
        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "npc"}],
        }
    assert adapter.reference_paths and not Path(adapter.reference_paths[0]).exists()
    assert [path.name for path in store.iterdir()] == ["npc.voice.pt"]

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "npc"}],
        }
        health = client.get("/health").json()
        assert health["voice_store"]["restored"] == 1
        assert health["voice_store"]["skipped"] == 0


def test_corrupt_and_checksum_tampered_files_are_skipped(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    settings = _settings(store)
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "tampered")
    path = store / "tampered.voice.pt"
    envelope = torch.load(path, map_location="cpu", weights_only=True)
    envelope["prompt"]["embedding"][0] += 10
    torch.save(envelope, path)
    (store / "broken.voice.pt").write_bytes(b"not a torch checkpoint")

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json() == {"count": 0, "voices": []}
        report = client.get("/health").json()["voice_store"]
        assert report["restored"] == 0
        assert report["skipped"] == 2
        assert {item["file"] for item in report["diagnostics"]} == {
            "broken.voice.pt",
            "tampered.voice.pt",
        }


def test_runtime_and_model_metadata_mismatch_are_skipped(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    settings = _settings(store)
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "runtime")
    path = store / "runtime.voice.pt"
    envelope = torch.load(path, map_location="cpu", weights_only=True)
    envelope["metadata"]["qwen_tts_version"] = "incompatible-version"
    torch.save(envelope, path)

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json()["count"] == 0
        assert client.get("/health").json()["voice_store"]["skipped"] == 1

    # A valid prompt is also rejected when the configured model identity changes.
    path.unlink()
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "model")
    with TestClient(
        create_app(adapter=PersistentFakeAdapter(), settings=_settings(store, model_id="test/model-v2"))
    ) as client:
        assert client.get("/v1/voices").json()["count"] == 0
        assert client.get("/health").json()["voice_store"]["skipped"] == 1


def test_local_model_snapshot_change_invalidates_prompt(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    weights = model / "model.safetensors"
    weights.write_bytes(b"a")
    marker = model / ".qwen_tts_model_complete.json"
    metadata_dir = model / ".cache" / "huggingface" / "download"
    metadata_dir.mkdir(parents=True)
    model_metadata = metadata_dir / "model.safetensors.metadata"
    model_metadata.write_text("commit-a\netag-a\ntime-a\n", encoding="utf-8")
    _write_completion_marker(model, "test/model", "commit-a")
    settings = _settings(store, model_id=str(model))
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "snapshot")

    marker_value = json.loads(marker.read_text(encoding="utf-8"))
    marker_value["completed_at_utc"] = "time-b"
    marker_value["snapshot_fingerprint"] = "0" * 64
    marker.write_text(json.dumps(marker_value), encoding="utf-8")
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json()["count"] == 1

    # The actual bytes, not a trusted marker digest, isolate same-path models.
    weights.write_bytes(b"b")
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json()["count"] == 0
        report = client.get("/health").json()["voice_store"]
        assert report["skipped"] == 1
        assert "snapshot" in report["diagnostics"][0]["message"]


def test_unmanaged_same_path_model_content_change_invalidates_prompt(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    model = tmp_path / "unmanaged-model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    weights = model / "model.safetensors"
    weights.write_bytes(b"a")
    settings = _settings(store, model_id=str(model))

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "unmanaged")

    weights.write_bytes(b"b")
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json()["count"] == 0
        report = client.get("/health").json()["voice_store"]
        assert report["skipped"] == 1
        assert "snapshot" in report["diagnostics"][0]["message"]


def test_incomplete_local_model_fails_closed_for_voice_persistence(tmp_path: Path) -> None:
    incomplete_model = tmp_path / "incomplete-model"
    incomplete_model.mkdir()
    (incomplete_model / "config.json").write_text("{}", encoding="utf-8")
    (incomplete_model / "model.safetensors").write_bytes(b"complete-shard")
    (incomplete_model / "model.safetensors.incomplete").write_bytes(b"partial-shard")

    with pytest.raises(RuntimeError, match="fingerprinted safely"):
        create_app(
            adapter=PersistentFakeAdapter(),
            settings=_settings(tmp_path / "voices", model_id=str(incomplete_model)),
        )


def test_atomic_overwrite_and_capacity_survive_restart(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    settings = _settings(store, capacity=2)
    adapter = PersistentFakeAdapter()
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        _register(client, "first")
        original = torch.load(store / "first.voice.pt", map_location="cpu", weights_only=True)
        _register(client, "first")
        replaced = torch.load(store / "first.voice.pt", map_location="cpu", weights_only=True)
        assert original["metadata"]["created_at"] == replaced["metadata"]["created_at"]
        assert replaced["metadata"]["prompt_sha256"] != original["metadata"]["prompt_sha256"]
        assert not list(store.glob("*.tmp"))
        _register(client, "second")
        _register(client, "third")
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "second"}, {"voice_id": "third"}],
        }
    assert not (store / "first.voice.pt").exists()

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "second"}, {"voice_id": "third"}],
        }


def test_restore_is_bounded_when_capacity_is_reduced(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    with TestClient(
        create_app(adapter=PersistentFakeAdapter(), settings=_settings(store, capacity=4))
    ) as client:
        for voice_id in ("first", "second", "third", "fourth"):
            _register(client, voice_id)

    with TestClient(
        create_app(adapter=PersistentFakeAdapter(), settings=_settings(store, capacity=2))
    ) as client:
        assert client.get("/v1/voices").json() == {
            "count": 2,
            "voices": [{"voice_id": "third"}, {"voice_id": "fourth"}],
        }
        assert client.get("/health").json()["voice_store"]["restored"] == 2
    assert sorted(path.name for path in store.glob("*.voice.pt")) == [
        "fourth.voice.pt",
        "third.voice.pt",
    ]


def test_invalid_timestamp_isolated_to_one_file(tmp_path: Path) -> None:
    store = tmp_path / "voices"
    settings = _settings(store)
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        _register(client, "valid")
        _register(client, "invalid")
    invalid_path = store / "invalid.voice.pt"
    envelope = torch.load(invalid_path, map_location="cpu", weights_only=True)
    envelope["metadata"]["updated_at"] = 123
    torch.save(envelope, invalid_path)

    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=settings)) as client:
        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "valid"}],
        }
        report = client.get("/health").json()["voice_store"]
        assert report["restored"] == 1
        assert report["skipped"] == 1


def test_eviction_cleanup_failure_does_not_turn_success_into_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "voices"
    settings = _settings(store, capacity=1)
    app = create_app(adapter=PersistentFakeAdapter(), settings=settings)
    with TestClient(app) as client:
        _register(client, "first")

        def fail_delete(_voice_id: str) -> None:
            raise PermissionError("private path must not reach health")

        monkeypatch.setattr(app.state.voice_store, "delete", fail_delete)
        _register(client, "second")
        assert client.get("/v1/voices").json() == {
            "count": 1,
            "voices": [{"voice_id": "second"}],
        }
        report = client.get("/health").json()["voice_store"]
        assert report["diagnostics"][-1] == {
            "file": "first.voice.pt",
            "code": "voice_store_cleanup_failed",
            "message": "An evicted voice file could not be removed.",
        }
        assert "private path" not in str(report)


def test_empty_store_starts_cleanly(tmp_path: Path) -> None:
    store = tmp_path / "empty"
    store.mkdir()
    with TestClient(create_app(adapter=PersistentFakeAdapter(), settings=_settings(store))) as client:
        assert client.get("/v1/voices").json() == {"count": 0, "voices": []}
        assert client.get("/health").json()["voice_store"] == {
            "enabled": True,
            "restored": 0,
            "skipped": 0,
            "diagnostics": [],
        }
