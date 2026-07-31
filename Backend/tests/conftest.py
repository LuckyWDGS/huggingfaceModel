from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from qwen_tts_backend.config import Settings
from qwen_tts_backend.model import AdapterStatus, AudioResult


class FakeAdapter:
    model_id = "test/fake-qwen"

    def __init__(self, *, delay: float = 0.0, sample_count: int = 9000) -> None:
        self.delay = delay
        self.sample_count = sample_count
        self.voice_calls: list[tuple[str, str]] = []
        self.synthesis_calls: list[tuple[str, str, object]] = []

    def status(self) -> AdapterStatus:
        return AdapterStatus("ready", "Deterministic test adapter.", self.model_id)

    def create_voice_prompt(self, reference_audio_path: str, reference_text: str) -> object:
        self.voice_calls.append((reference_audio_path, reference_text))
        return {"path": reference_audio_path, "transcript_length": len(reference_text)}

    def synthesize(self, text: str, language: str, voice_prompt: object) -> AudioResult:
        self.synthesis_calls.append((text, language, voice_prompt))
        if self.delay:
            time.sleep(self.delay)
        samples = np.linspace(-0.25, 0.25, self.sample_count, dtype=np.float32)
        return AudioResult(samples, 24000)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        max_pending_segments=2,
        max_global_jobs=8,
        pcm_chunk_samples=4096,
        voice_store_enabled=False,
    )


@pytest.fixture
def reference_audio(tmp_path: Path) -> Path:
    path = tmp_path / "authorized_reference.wav"
    import wave

    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\x00\x00" * 2400)
    return path
