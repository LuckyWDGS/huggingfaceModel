from __future__ import annotations

import json
from pathlib import Path

import pytest

from qwen_tts_backend.model_store import (
    COMPLETION_MARKER,
    ModelStoreError,
    _write_completion_marker,
    build_parser,
    ensure_local_model,
    validate_local_model,
)


REPO_ID = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
REVISION = "main"


def _write_minimal_model(local_dir: Path) -> None:
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "config.json").write_text("{}", encoding="utf-8")
    (local_dir / "model-00001-of-00001.safetensors").write_bytes(b"test-weight")


def _write_marker(local_dir: Path) -> None:
    _write_completion_marker(local_dir, REPO_ID, REVISION)


def test_cli_default_repo_is_the_06b_base_model(tmp_path: Path) -> None:
    args = build_parser().parse_args(["--local-dir", str(tmp_path), "--check-only"])
    assert args.repo_id == REPO_ID


def test_complete_local_model_skips_hugging_face(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)

    def unexpected_download(**_: object) -> str:
        raise AssertionError("complete local model must not contact Hugging Face")

    assert ensure_local_model(REPO_ID, tmp_path, downloader=unexpected_download) == tmp_path.resolve()


def test_missing_model_falls_back_to_online_snapshot_and_marks_complete(tmp_path: Path) -> None:
    calls: list[bool] = []

    def fake_download(**kwargs: object) -> str:
        offline = bool(kwargs["local_files_only"])
        calls.append(offline)
        if offline:
            raise FileNotFoundError("not cached")
        _write_minimal_model(tmp_path)
        return str(tmp_path)

    resolved = ensure_local_model(REPO_ID, tmp_path, downloader=fake_download)
    assert resolved == tmp_path.resolve()
    assert calls == [True, False]
    assert (tmp_path / COMPLETION_MARKER).is_file()
    assert validate_local_model(tmp_path, REPO_ID, REVISION)[0]


def test_partial_download_is_not_accepted_in_check_only_mode(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)
    (tmp_path / "weight.safetensors.incomplete").write_bytes(b"partial")

    with pytest.raises(ModelStoreError, match="本地模型"):
        ensure_local_model(
            REPO_ID,
            tmp_path,
            allow_download=False,
            downloader=lambda **_: str(tmp_path),
        )


def test_local_cache_can_create_completion_marker_without_network(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    calls = 0

    def local_cache(**kwargs: object) -> str:
        nonlocal calls
        calls += 1
        assert kwargs["local_files_only"] is True
        return str(tmp_path)

    ensure_local_model(REPO_ID, tmp_path, allow_download=False, downloader=local_cache)
    assert calls == 1
    marker = json.loads((tmp_path / COMPLETION_MARKER).read_text(encoding="utf-8"))
    assert len(marker["snapshot_fingerprint"]) == 64


def test_deleted_file_invalidates_completion_marker(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)
    (tmp_path / "model-00001-of-00001.safetensors").unlink()

    valid, reason = validate_local_model(tmp_path, REPO_ID, REVISION)
    assert not valid
    assert "权重" in reason or "缺失" in reason


@pytest.mark.parametrize("workers", ["1", "4", "16"])
def test_download_worker_environment_is_forwarded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workers: str,
) -> None:
    monkeypatch.setenv("QWEN_TTS_DOWNLOAD_WORKERS", workers)
    observed: list[int] = []

    def fake_download(**kwargs: object) -> str:
        observed.append(int(kwargs["max_workers"]))
        _write_minimal_model(tmp_path)
        return str(tmp_path)

    ensure_local_model(REPO_ID, tmp_path, downloader=fake_download)
    assert observed == [int(workers)]


@pytest.mark.parametrize("workers", ["0", "17", "many", "1.5", ""])
def test_download_worker_environment_is_strictly_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workers: str,
) -> None:
    monkeypatch.setenv("QWEN_TTS_DOWNLOAD_WORKERS", workers)

    with pytest.raises(ModelStoreError, match="QWEN_TTS_DOWNLOAD_WORKERS"):
        ensure_local_model(
            REPO_ID,
            tmp_path,
            downloader=lambda **_: pytest.fail("invalid worker count reached downloader"),
        )


def test_same_size_content_change_invalidates_completion_marker(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)
    weights = tmp_path / "model-00001-of-00001.safetensors"
    original_size = weights.stat().st_size
    weights.write_bytes(b"other-value")
    assert weights.stat().st_size == original_size

    valid, reason = validate_local_model(tmp_path, REPO_ID, REVISION)

    assert not valid
    assert "内容校验" in reason


def test_tampered_snapshot_fingerprint_invalidates_marker(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)
    marker_path = tmp_path / COMPLETION_MARKER
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["snapshot_fingerprint"] = "0" * 64
    marker_path.write_text(json.dumps(marker), encoding="utf-8")

    valid, reason = validate_local_model(tmp_path, REPO_ID, REVISION)

    assert not valid
    assert "模型指纹" in reason


def test_legacy_marker_is_upgraded_from_local_cache_without_network(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    marker_path = tmp_path / COMPLETION_MARKER
    marker_path.write_text(
        json.dumps(
            {
                "repo_id": REPO_ID,
                "revision": REVISION,
                "files": {
                    "config.json": (tmp_path / "config.json").stat().st_size,
                    "model-00001-of-00001.safetensors": (
                        tmp_path / "model-00001-of-00001.safetensors"
                    ).stat().st_size,
                },
            }
        ),
        encoding="utf-8",
    )
    calls: list[bool] = []

    def local_cache(**kwargs: object) -> str:
        calls.append(bool(kwargs["local_files_only"]))
        return str(tmp_path)

    ensure_local_model(
        REPO_ID,
        tmp_path,
        allow_download=False,
        downloader=local_cache,
    )

    upgraded = json.loads(marker_path.read_text(encoding="utf-8"))
    assert calls == [True]
    assert set(upgraded["file_sha256"]) == set(upgraded["files"])
    assert validate_local_model(tmp_path, REPO_ID, REVISION)[0]


def test_strict_marker_ignores_unrelated_hugging_face_cache_partial(
    tmp_path: Path,
) -> None:
    _write_minimal_model(tmp_path)
    _write_marker(tmp_path)
    partial = tmp_path / ".cache" / "huggingface" / "download" / "old.incomplete"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"stale-cache")

    assert validate_local_model(tmp_path, REPO_ID, REVISION)[0]
    assert ensure_local_model(
        REPO_ID,
        tmp_path,
        downloader=lambda **_: pytest.fail("strict marker must skip downloading"),
    ) == tmp_path.resolve()


def test_cache_partial_without_marker_remains_fail_closed(tmp_path: Path) -> None:
    _write_minimal_model(tmp_path)
    partial = tmp_path / ".cache" / "huggingface" / "download" / "old.incomplete"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"stale-cache")

    valid, reason = validate_local_model(
        tmp_path,
        REPO_ID,
        REVISION,
        require_marker=False,
    )

    assert not valid
    assert "缓存分片" in reason


def test_modelscope_maps_main_to_master_and_writes_strict_hf_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QWEN_TTS_DOWNLOAD_SOURCE", "modelscope")
    monkeypatch.setenv("QWEN_TTS_DOWNLOAD_WORKERS", "1")
    partial = tmp_path / ".cache" / "huggingface" / "download" / "old.incomplete"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"abandoned-hf-partial")
    calls: list[dict[str, object]] = []

    def fake_modelscope(**kwargs: object) -> str:
        calls.append(kwargs)
        _write_minimal_model(tmp_path)
        return str(tmp_path)

    resolved = ensure_local_model(
        REPO_ID,
        tmp_path,
        revision="main",
        downloader=lambda **_: pytest.fail("Hugging Face downloader was selected"),
        modelscope_downloader=fake_modelscope,
    )

    assert resolved == tmp_path.resolve()
    assert calls == [
        {
            "model_id": REPO_ID,
            "revision": "master",
            "local_dir": str(tmp_path.resolve()),
            "token": None,
            "max_workers": 1,
        }
    ]
    marker = json.loads((tmp_path / COMPLETION_MARKER).read_text(encoding="utf-8"))
    assert marker["repo_id"] == REPO_ID
    assert marker["revision"] == "main"
    assert set(marker["file_sha256"]) == set(marker["files"])
    assert all(len(value) == 64 for value in marker["file_sha256"].values())
    assert validate_local_model(tmp_path, REPO_ID, "main")[0]


def test_invalid_download_source_fails_before_downloader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("QWEN_TTS_DOWNLOAD_SOURCE", "unknown")

    with pytest.raises(ModelStoreError, match="QWEN_TTS_DOWNLOAD_SOURCE"):
        ensure_local_model(
            REPO_ID,
            tmp_path,
            downloader=lambda **_: pytest.fail("invalid source reached downloader"),
        )
