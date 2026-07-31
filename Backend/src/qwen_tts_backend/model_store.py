from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


COMPLETION_MARKER = ".qwen_tts_model_complete.json"


class ModelStoreError(RuntimeError):
    """Raised when the requested local model cannot be validated or downloaded."""


def _has_model_weights(local_dir: Path) -> bool:
    patterns = ("*.safetensors", "*.bin", "*.pt", "*.pth")
    return any(next(local_dir.rglob(pattern), None) is not None for pattern in patterns)


def _model_file_inventory(local_dir: Path) -> dict[str, int]:
    inventory: dict[str, int] = {}
    for path in local_dir.rglob("*"):
        if not path.is_file() or ".cache" in path.relative_to(local_dir).parts:
            continue
        if path.name in {COMPLETION_MARKER, f"{COMPLETION_MARKER}.tmp"}:
            continue
        inventory[path.relative_to(local_dir).as_posix()] = path.stat().st_size
    return dict(sorted(inventory.items()))


def _model_file_hashes(local_dir: Path, inventory: dict[str, int]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for relative_name in inventory:
        digest = hashlib.sha256()
        with (local_dir / relative_name).open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        hashes[relative_name] = digest.hexdigest()
    return hashes


def _hugging_face_metadata(local_dir: Path) -> dict[str, list[str]]:
    metadata_root = local_dir / ".cache" / "huggingface" / "download"
    metadata: dict[str, list[str]] = {}
    if metadata_root.is_dir():
        for path in sorted(metadata_root.rglob("*.metadata")):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
                relative = path.relative_to(metadata_root).as_posix()
            except OSError:
                continue
            metadata[relative] = lines[:2]
    return metadata


def _snapshot_fingerprint(
    local_dir: Path,
    repo_id: str | None,
    revision: str | None,
    inventory: dict[str, int],
    file_sha256: dict[str, str],
) -> str:
    identity = {
        "repo_id": repo_id,
        "revision": revision,
        "files": inventory,
        "file_sha256": file_sha256,
        "huggingface_metadata": _hugging_face_metadata(local_dir),
    }
    canonical = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def fingerprint_local_model(local_dir: Path) -> str:
    """Fingerprint actual local model bytes without trusting a stored marker digest."""
    local_dir = local_dir.expanduser().resolve()
    if not local_dir.is_dir():
        raise ModelStoreError("本地模型目录不存在，无法建立内容指纹")
    if any(
        ".cache" not in path.relative_to(local_dir).parts
        for path in local_dir.rglob("*.incomplete")
    ):
        raise ModelStoreError("本地模型包含未完成文件，无法建立内容指纹")
    if not (local_dir / "config.json").is_file() or not _has_model_weights(local_dir):
        raise ModelStoreError("本地模型缺少配置或权重，无法建立内容指纹")

    repo_id: str | None = None
    revision: str | None = None
    marker_path = local_dir / COMPLETION_MARKER
    if marker_path.is_file():
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            marker = None
        if isinstance(marker, dict):
            marker_repo = marker.get("repo_id")
            marker_revision = marker.get("revision")
            if isinstance(marker_repo, str) and isinstance(marker_revision, str):
                repo_id = marker_repo
                revision = marker_revision

    inventory = _model_file_inventory(local_dir)
    file_sha256 = _model_file_hashes(local_dir, inventory)
    return _snapshot_fingerprint(
        local_dir, repo_id, revision, inventory, file_sha256
    )


def validate_local_model(
    local_dir: Path,
    repo_id: str,
    revision: str,
    *,
    require_marker: bool = True,
    allow_cache_incomplete: bool = False,
) -> tuple[bool, str]:
    """Validate the minimum artifacts and our post-snapshot completion marker."""
    if not local_dir.is_dir():
        return False, "本地模型目录不存在"
    incomplete_files = list(local_dir.rglob("*.incomplete"))
    if any(
        ".cache" not in path.relative_to(local_dir).parts
        for path in incomplete_files
    ):
        return False, "发现未完成的分片文件，需要继续下载"
    if not (local_dir / "config.json").is_file():
        return False, "缺少 config.json"
    if not _has_model_weights(local_dir):
        return False, "没有找到模型权重文件"

    if not require_marker:
        if incomplete_files and not allow_cache_incomplete:
            return False, "发现未完成的缓存分片，需要继续下载"
        return True, "模型文件可用"

    marker_path = local_dir / COMPLETION_MARKER
    if not marker_path.is_file():
        return False, "缺少完整下载标记"
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "完整下载标记损坏"
    if marker.get("repo_id") != repo_id or marker.get("revision") != revision:
        return False, "完整下载标记与当前模型或版本不匹配"
    expected_files = marker.get("files")
    if not isinstance(expected_files, dict) or not expected_files:
        return False, "完整下载标记缺少模型文件清单"
    expected_hashes = marker.get("file_sha256")
    if not isinstance(expected_hashes, dict) or set(expected_hashes) != set(expected_files):
        return False, "完整下载标记缺少模型内容校验值"
    for relative_name, expected_size in expected_files.items():
        if not isinstance(relative_name, str) or not isinstance(expected_size, int) or expected_size < 0:
            return False, "完整下载标记包含无效文件记录"
        relative_path = Path(relative_name)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return False, "完整下载标记包含无效文件记录"
        model_file = local_dir / relative_path
        if not model_file.is_file():
            return False, f"模型文件缺失：{relative_name}"
        if model_file.stat().st_size != expected_size:
            return False, f"模型文件大小不匹配：{relative_name}"
        expected_hash = expected_hashes.get(relative_name)
        if (
            not isinstance(expected_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None
        ):
            return False, "完整下载标记包含无效内容校验值"
    actual_inventory = _model_file_inventory(local_dir)
    if actual_inventory != expected_files:
        return False, "本地模型文件清单已改变"
    try:
        actual_hashes = _model_file_hashes(local_dir, actual_inventory)
    except OSError:
        return False, "无法读取本地模型文件进行内容校验"
    if actual_hashes != expected_hashes:
        return False, "本地模型文件内容校验失败"
    recorded_fingerprint = marker.get("snapshot_fingerprint")
    expected_fingerprint = _snapshot_fingerprint(
        local_dir, repo_id, revision, actual_inventory, actual_hashes
    )
    if recorded_fingerprint != expected_fingerprint:
        return False, "完整下载标记的模型指纹不匹配"
    return True, "本地模型完整"


def _write_completion_marker(local_dir: Path, repo_id: str, revision: str) -> None:
    inventory = _model_file_inventory(local_dir)
    file_sha256 = _model_file_hashes(local_dir, inventory)
    marker = {
        "repo_id": repo_id,
        "revision": revision,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "files": inventory,
        "file_sha256": file_sha256,
        "snapshot_fingerprint": _snapshot_fingerprint(
            local_dir, repo_id, revision, inventory, file_sha256
        ),
    }
    temporary = local_dir / f"{COMPLETION_MARKER}.tmp"
    temporary.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(local_dir / COMPLETION_MARKER)


def _default_snapshot_downloader(**kwargs: Any) -> str:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise ModelStoreError("缺少 huggingface_hub；请先运行一键启动脚本安装依赖。") from exc
    return str(snapshot_download(**kwargs))


def _default_modelscope_downloader(**kwargs: Any) -> str:
    try:
        from modelscope import snapshot_download
    except ImportError as exc:
        raise ModelStoreError("缺少 modelscope；请先运行一键启动脚本安装依赖。") from exc
    return str(snapshot_download(**kwargs))


def _download_source() -> str:
    source = os.environ.get("QWEN_TTS_DOWNLOAD_SOURCE", "huggingface").strip().lower()
    if source not in {"huggingface", "modelscope"}:
        raise ModelStoreError(
            "QWEN_TTS_DOWNLOAD_SOURCE 必须是 huggingface 或 modelscope。"
        )
    return source


def _modelscope_revision(revision: str) -> str:
    return "master" if revision == "main" else revision


def _download_workers() -> int:
    raw = os.environ.get("QWEN_TTS_DOWNLOAD_WORKERS", "4").strip()
    try:
        workers = int(raw)
    except ValueError:
        raise ModelStoreError(
            "QWEN_TTS_DOWNLOAD_WORKERS 必须是 1 到 16 的整数。"
        ) from None
    if not 1 <= workers <= 16:
        raise ModelStoreError("QWEN_TTS_DOWNLOAD_WORKERS 必须在 1 到 16 之间。")
    return workers


def ensure_local_model(
    repo_id: str,
    local_dir: Path,
    revision: str = "main",
    *,
    allow_download: bool = True,
    force_download: bool = False,
    downloader: Callable[..., str] | None = None,
    modelscope_downloader: Callable[..., str] | None = None,
) -> Path:
    """Reuse a verified local snapshot or prepare it through the selected source."""
    local_dir = local_dir.expanduser().resolve()
    valid, _ = validate_local_model(local_dir, repo_id, revision)
    if valid and not force_download:
        return local_dir

    local_dir.mkdir(parents=True, exist_ok=True)
    source = _download_source()
    workers = _download_workers()

    if source == "modelscope":
        if not allow_download:
            _, reason = validate_local_model(local_dir, repo_id, revision)
            raise ModelStoreError(f"本地模型不可用：{reason}。")
        download_snapshot = modelscope_downloader or _default_modelscope_downloader
        try:
            download_snapshot(
                model_id=repo_id,
                revision=_modelscope_revision(revision),
                local_dir=str(local_dir),
                token=os.environ.get("MODELSCOPE_API_TOKEN") or None,
                max_workers=workers,
            )
        except ModelStoreError:
            raise
        except Exception as exc:
            raise ModelStoreError(
                f"从 ModelScope 下载模型失败：{type(exc).__name__}。请检查网络、磁盘空间和访问权限。"
            ) from None
        valid_without_marker, reason = validate_local_model(
            local_dir,
            repo_id,
            revision,
            require_marker=False,
            allow_cache_incomplete=True,
        )
        if not valid_without_marker:
            raise ModelStoreError(f"ModelScope 下载结束但校验失败：{reason}。")
        _write_completion_marker(local_dir, repo_id, revision)
        valid_after_marker, reason = validate_local_model(
            local_dir, repo_id, revision
        )
        if not valid_after_marker:
            raise ModelStoreError(f"ModelScope 完成标记严格校验失败：{reason}。")
        return local_dir

    download_snapshot = downloader or _default_snapshot_downloader
    common_arguments: dict[str, Any] = {
        "repo_id": repo_id,
        "revision": revision,
        "local_dir": str(local_dir),
        "token": os.environ.get("HF_TOKEN") or None,
        "max_workers": workers,
    }

    if not force_download:
        try:
            download_snapshot(**common_arguments, local_files_only=True)
            valid_without_marker, reason = validate_local_model(
                local_dir, repo_id, revision, require_marker=False
            )
            if valid_without_marker:
                _write_completion_marker(local_dir, repo_id, revision)
                return local_dir
            if not allow_download:
                raise ModelStoreError(f"本地模型不完整：{reason}。")
        except ModelStoreError:
            raise
        except Exception:
            if not allow_download:
                raise ModelStoreError("本地模型不存在或不完整，并且当前禁止联网下载。") from None

    if not allow_download:
        _, reason = validate_local_model(local_dir, repo_id, revision)
        raise ModelStoreError(f"本地模型不可用：{reason}。")

    try:
        download_snapshot(
            **common_arguments,
            local_files_only=False,
            force_download=force_download,
        )
    except Exception as exc:
        raise ModelStoreError(
            f"从 Hugging Face 下载模型失败：{type(exc).__name__}。请检查网络、磁盘空间和 HF_TOKEN。"
        ) from None

    valid_without_marker, reason = validate_local_model(
        local_dir, repo_id, revision, require_marker=False
    )
    if not valid_without_marker:
        raise ModelStoreError(f"模型下载结束但校验失败：{reason}。")
    _write_completion_marker(local_dir, repo_id, revision)
    return local_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="检查并准备 Qwen3-TTS 本地模型快照。")
    parser.add_argument("--repo-id", default="Qwen/Qwen3-TTS-12Hz-0.6B-Base")
    parser.add_argument("--revision", default="main")
    parser.add_argument("--local-dir", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true", help="只检查本地文件，不联网下载。")
    parser.add_argument("--force-download", action="store_true", help="忽略完成标记并重新核对/下载快照。")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        resolved = ensure_local_model(
            args.repo_id,
            args.local_dir,
            args.revision,
            allow_download=not args.check_only,
            force_download=args.force_download,
        )
    except ModelStoreError as exc:
        print(f"[模型检查失败] {exc}", file=sys.stderr)
        return 2
    print(str(resolved))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
