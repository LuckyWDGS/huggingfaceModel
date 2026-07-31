from __future__ import annotations

from pathlib import Path

from qwen_tts_backend.config import Settings


MODEL_06B = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
MODEL_17B = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"


def test_default_model_and_voice_store_are_scoped_to_06b() -> None:
    settings = Settings()

    assert settings.model_id == MODEL_06B
    assert Path(settings.voice_store).name == "Qwen3-TTS-12Hz-0.6B-Base"


def test_changing_model_id_derives_an_independent_voice_store() -> None:
    small = Settings(model_id=MODEL_06B)
    large = Settings(model_id=MODEL_17B)

    assert Path(small.voice_store).name == "Qwen3-TTS-12Hz-0.6B-Base"
    assert Path(large.voice_store).name == "Qwen3-TTS-12Hz-1.7B-Base"
    assert small.voice_store != large.voice_store


def test_explicit_voice_store_override_is_preserved(tmp_path: Path) -> None:
    explicit = tmp_path / "private-store"
    settings = Settings(model_id=MODEL_17B, voice_store=str(explicit))

    assert settings.voice_store == str(explicit)
