from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _model_storage_key(model_id: str) -> str:
    """Derive a safe stable directory name from a repo id or local path."""
    leaf = model_id.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", leaf).strip("._-")
    if safe:
        return safe[:128]
    digest = hashlib.sha256(model_id.encode("utf-8")).hexdigest()[:12]
    return f"model-{digest}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QWEN_TTS_", extra="ignore")

    model_id: str = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
    device: str = "cuda:0"
    dtype: str = "bfloat16"
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)

    protocol_version: int = 1
    sample_rate: int = 24000
    channels: int = 1
    bits_per_sample: int = 16
    pcm_chunk_samples: int = Field(default=4096, ge=1, le=65536)

    max_segment_codepoints: int = Field(default=512, ge=1, le=512)
    max_segment_utf8_bytes: int = Field(default=2048, ge=1, le=2048)
    max_delta_codepoints: int = Field(default=2048, ge=1, le=2048)
    max_delta_utf8_bytes: int = Field(default=8192, ge=1, le=8192)
    max_pending_segments: int = Field(default=8, ge=1, le=8)
    max_pending_text_utf8_bytes: int = Field(default=8192, ge=1, le=8192)
    max_global_jobs: int = Field(default=64, ge=1, le=1024)
    backpressure_retry_after_ms: int = Field(default=100, ge=10, le=5000)
    max_pcm_payload_bytes: int = Field(default=1048576, ge=2, le=1048576)
    max_segment_pcm_bytes: int = Field(default=12_000_000, ge=2, le=48_000_000)
    max_generation_pcm_bytes: int = Field(default=48_000_000, ge=2, le=192_000_000)
    max_control_frame_utf8_bytes: int = Field(default=16384, ge=1024, le=65536)
    send_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    shutdown_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    max_connections: int = Field(default=16, ge=1, le=1024)
    max_cached_voices: int = Field(default=32, ge=1, le=256)
    max_reference_upload_bytes: int = Field(default=20_000_000, ge=1024, le=100_000_000)
    max_reference_duration_seconds: float = Field(default=30.0, gt=0, le=300)
    voice_store: str = ""
    voice_store_enabled: bool = True
    max_voice_store_file_bytes: int = Field(default=100_000_000, ge=1024, le=500_000_000)
    web_console_enabled: bool = True
    web_console_dist: str = str(BACKEND_ROOT / "web" / "dist")

    @model_validator(mode="after")
    def derive_model_scoped_voice_store(self) -> "Settings":
        if not self.voice_store.strip():
            self.voice_store = str(
                BACKEND_ROOT / "voice-store" / _model_storage_key(self.model_id)
            )
        return self
