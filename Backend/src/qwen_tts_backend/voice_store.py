from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .model_store import ModelStoreError, fingerprint_local_model

SCHEMA = "qwen-tts-voice-prompt"
SCHEMA_VERSION = 3
VOICE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
LOGGER = logging.getLogger(__name__)
MAX_PUBLIC_DIAGNOSTICS = 64


@dataclass(frozen=True, slots=True)
class StoreDiagnostic:
    file: str
    code: str
    message: str


@dataclass(slots=True)
class RestoreReport:
    restored: int = 0
    skipped: int = 0
    diagnostics: list[StoreDiagnostic] = field(default_factory=list)

    def add_diagnostic(self, diagnostic: StoreDiagnostic) -> None:
        if len(self.diagnostics) < MAX_PUBLIC_DIAGNOSTICS:
            self.diagnostics.append(diagnostic)

    def as_dict(self, enabled: bool) -> dict[str, Any]:
        return {
            "enabled": enabled,
            "restored": self.restored,
            "skipped": self.skipped,
            "diagnostics": [
                {"file": item.file, "code": item.code, "message": item.message}
                for item in self.diagnostics
            ],
        }


def _package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unavailable"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _model_fingerprint(model_id: str) -> str:
    """Build a stable identity and hash actual bytes for every local model."""
    identity: dict[str, Any] = {"model_id": model_id}
    model_path = Path(model_id).expanduser()
    if model_path.is_dir():
        try:
            identity["snapshot_fingerprint"] = fingerprint_local_model(model_path)
        except (ModelStoreError, OSError, ValueError) as exc:
            raise RuntimeError(
                "Local model content could not be fingerprinted safely; "
                "voice persistence is unavailable."
            ) from exc

    canonical = json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class VoiceStore:
    def __init__(self, directory: str | Path, model_id: str, max_file_bytes: int) -> None:
        self.directory = Path(directory).expanduser().resolve()
        self.model_id = model_id
        self.model_fingerprint = _model_fingerprint(model_id)
        self.max_file_bytes = max_file_bytes
        self.qwen_tts_version = _package_version("qwen-tts")
        self.torch_version = _package_version("torch")
        self._known_metadata: dict[str, dict[str, Any]] = {}

    def _torch(self):
        try:
            import torch
        except ImportError:
            raise RuntimeError("Voice persistence requires the configured Torch runtime.") from None
        return torch

    def _path(self, voice_id: str) -> Path:
        if VOICE_ID_PATTERN.fullmatch(voice_id) is None:
            raise ValueError("voice_id is unsafe for persistent storage")
        return self.directory / f"{voice_id}.voice.pt"

    def _normalize(self, value: Any, *, depth: int = 0) -> Any:
        if depth > 32:
            raise ValueError("Voice prompt nesting exceeds the storage limit.")
        torch = self._torch()
        if torch.is_tensor(value):
            if value.layout != torch.strided or value.is_quantized:
                raise ValueError("Only dense, non-quantized tensors may be persisted.")
            return value.detach().to(device="cpu").contiguous().clone()
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, (list, tuple)):
            return [self._normalize(item, depth=depth + 1) for item in value]
        if isinstance(value, dict):
            if not all(isinstance(key, str) for key in value):
                raise ValueError("Voice prompt dictionaries require string keys.")
            return {
                key: self._normalize(item, depth=depth + 1)
                for key, item in sorted(value.items())
            }
        raise ValueError(f"Unsupported voice prompt value: {type(value).__name__}.")

    def _hash(self, value: Any) -> str:
        torch = self._torch()
        digest = hashlib.sha256()

        def visit(item: Any) -> None:
            if torch.is_tensor(item):
                tensor = item.detach().to(device="cpu").contiguous()
                digest.update(b"tensor\0")
                digest.update(str(tensor.dtype).encode("ascii"))
                digest.update(b"\0")
                digest.update(",".join(str(part) for part in tensor.shape).encode("ascii"))
                digest.update(b"\0")
                digest.update(tensor.view(torch.uint8).numpy().tobytes())
            elif item is None:
                digest.update(b"none\0")
            elif isinstance(item, bool):
                digest.update(b"bool\0" + (b"1" if item else b"0"))
            elif isinstance(item, int):
                digest.update(b"int\0" + str(item).encode("ascii") + b"\0")
            elif isinstance(item, float):
                digest.update(b"float\0" + item.hex().encode("ascii") + b"\0")
            elif isinstance(item, str):
                encoded = item.encode("utf-8")
                digest.update(b"str\0" + len(encoded).to_bytes(8, "little") + encoded)
            elif isinstance(item, list):
                digest.update(b"list\0" + len(item).to_bytes(8, "little"))
                for child in item:
                    visit(child)
            elif isinstance(item, dict):
                digest.update(b"dict\0" + len(item).to_bytes(8, "little"))
                for key in sorted(item):
                    visit(key)
                    visit(item[key])
            else:
                raise ValueError("Unsafe value found in stored prompt.")

        visit(value)
        return digest.hexdigest()

    def save(self, voice_id: str, prompt: Any) -> dict[str, Any]:
        torch = self._torch()
        normalized = self._normalize(prompt)
        now = _utc_now()
        previous = self._known_metadata.get(voice_id, {})
        metadata = {
            "schema": SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "voice_id": voice_id,
            "model_id": self.model_id,
            "model_fingerprint": self.model_fingerprint,
            "qwen_tts_version": self.qwen_tts_version,
            "torch_version": self.torch_version,
            "prompt_sha256": self._hash(normalized),
            "created_at": previous.get("created_at", now),
            "updated_at": now,
        }
        envelope = {"metadata": metadata, "prompt": normalized}
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self._path(voice_id)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{voice_id}.", suffix=".tmp", dir=self.directory
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        try:
            torch.save(envelope, temporary)
            if temporary.stat().st_size > self.max_file_bytes:
                raise ValueError("Serialized voice prompt exceeds the storage limit.")
            with temporary.open("r+b") as stored:
                stored.flush()
                os.fsync(stored.fileno())
            os.replace(temporary, destination)
            if os.name != "nt":
                directory_fd = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)
        self._known_metadata[voice_id] = metadata
        return metadata

    def metadata(self, voice_id: str) -> dict[str, Any] | None:
        """Return a sanitized copy suitable for public voice-management APIs."""
        stored = self._known_metadata.get(voice_id)
        if stored is None:
            return None
        return {
            "voice_id": voice_id,
            "created_at": stored.get("created_at"),
            "updated_at": stored.get("updated_at"),
        }

    def delete(self, voice_id: str) -> bool:
        path = self._path(voice_id)
        try:
            path.unlink()
        except FileNotFoundError:
            existed = False
        else:
            existed = True
        self._known_metadata.pop(voice_id, None)
        return existed

    def restore(
        self, max_entries: int
    ) -> tuple[list[tuple[str, Any, dict[str, Any]]], RestoreReport]:
        if max_entries < 1:
            raise ValueError("Voice restore capacity must be positive.")
        report = RestoreReport()
        if not self.directory.exists():
            return [], report
        recovered: list[tuple[str, Any, dict[str, Any]]] = []
        for path in self.directory.glob("*.voice.pt"):
            try:
                prompt, metadata = self._load_one(path)
                recovered.append((metadata["voice_id"], prompt, metadata))
                recovered.sort(
                    key=lambda item: (self._parse_timestamp(item[2]["updated_at"]), item[0])
                )
                if len(recovered) > max_entries:
                    evicted_id, _evicted_prompt, _evicted_metadata = recovered.pop(0)
                    try:
                        self._path(evicted_id).unlink(missing_ok=True)
                    except OSError:
                        report.add_diagnostic(
                            StoreDiagnostic(
                                file=f"{evicted_id}.voice.pt",
                                code="voice_store_cleanup_failed",
                                message="An over-capacity voice file could not be removed.",
                            )
                        )
            except Exception as exc:
                public_message = (
                    str(exc)
                    if isinstance(exc, ValueError)
                    else "voice prompt file could not be restored"
                )
                diagnostic = StoreDiagnostic(
                    file=path.name,
                    code="voice_store_skipped",
                    message=public_message,
                )
                report.skipped += 1
                report.add_diagnostic(diagnostic)
                LOGGER.warning("Skipping persisted voice %s: %s", path.name, exc)
        self._known_metadata = {item[0]: item[2] for item in recovered}
        report.restored = len(recovered)
        return recovered, report

    @staticmethod
    def _parse_timestamp(value: Any) -> datetime:
        if not isinstance(value, str):
            raise ValueError("voice-store timestamp has an invalid type")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("voice-store timestamp is invalid") from None
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ValueError("voice-store timestamp must use UTC")
        return parsed

    def _load_one(self, path: Path) -> tuple[Any, dict[str, Any]]:
        torch = self._torch()
        if path.is_symlink():
            raise ValueError("symbolic links are not accepted in the voice store")
        if path.stat().st_size > self.max_file_bytes:
            raise ValueError("file exceeds the configured size limit")
        try:
            envelope = torch.load(path, map_location="cpu", weights_only=True)
        except Exception:
            raise ValueError("voice prompt file could not be read safely") from None
        if not isinstance(envelope, dict) or set(envelope) != {"metadata", "prompt"}:
            raise ValueError("invalid voice-store envelope")
        metadata = envelope["metadata"]
        if not isinstance(metadata, dict):
            raise ValueError("invalid voice-store metadata")
        required = {
            "schema",
            "schema_version",
            "voice_id",
            "model_id",
            "model_fingerprint",
            "qwen_tts_version",
            "torch_version",
            "prompt_sha256",
            "created_at",
            "updated_at",
        }
        if set(metadata) != required:
            raise ValueError("voice-store metadata is incomplete")
        if not isinstance(metadata["schema"], str):
            raise ValueError("voice-store schema has an invalid type")
        if not isinstance(metadata["schema_version"], int) or isinstance(
            metadata["schema_version"], bool
        ):
            raise ValueError("voice-store schema version has an invalid type")
        voice_id = metadata["voice_id"]
        if not isinstance(voice_id, str) or self._path(voice_id).name != path.name:
            raise ValueError("voice id does not match the file name")
        if metadata["schema"] != SCHEMA or metadata["schema_version"] != SCHEMA_VERSION:
            raise ValueError("voice-store schema is incompatible")
        if metadata["model_id"] != self.model_id:
            raise ValueError("voice prompt model id is incompatible")
        if (
            not isinstance(metadata["model_fingerprint"], str)
            or re.fullmatch(r"[0-9a-f]{64}", metadata["model_fingerprint"]) is None
            or metadata["model_fingerprint"] != self.model_fingerprint
        ):
            raise ValueError("voice prompt model snapshot is incompatible")
        if not isinstance(metadata["qwen_tts_version"], str) or metadata[
            "qwen_tts_version"
        ] != self.qwen_tts_version:
            raise ValueError("voice prompt qwen-tts version is incompatible")
        if not isinstance(metadata["torch_version"], str) or metadata[
            "torch_version"
        ] != self.torch_version:
            raise ValueError("voice prompt Torch version is incompatible")
        if (
            not isinstance(metadata["prompt_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", metadata["prompt_sha256"]) is None
        ):
            raise ValueError("voice prompt checksum is invalid")
        created_at = self._parse_timestamp(metadata["created_at"])
        updated_at = self._parse_timestamp(metadata["updated_at"])
        if updated_at < created_at:
            raise ValueError("voice-store timestamps are inconsistent")
        prompt = self._normalize(envelope["prompt"])
        if metadata["prompt_sha256"] != self._hash(prompt):
            raise ValueError("voice prompt checksum mismatch")
        return prompt, metadata
