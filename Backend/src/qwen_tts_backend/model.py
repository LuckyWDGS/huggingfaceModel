from __future__ import annotations

import importlib.util
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from .config import Settings
from .errors import ModelUnavailableError


@dataclass(frozen=True, slots=True)
class AudioResult:
    samples: np.ndarray
    sample_rate: int


@dataclass(frozen=True, slots=True)
class AdapterStatus:
    state: str
    message: str
    model_id: str


class TTSModelAdapter(Protocol):
    model_id: str

    def status(self) -> AdapterStatus: ...

    def create_voice_prompt(self, reference_audio_path: str, reference_text: str) -> Any: ...

    def synthesize(self, text: str, language: str, voice_prompt: Any) -> AudioResult: ...


class QwenTTSAdapter:
    """Lazy, real Qwen3-TTS adapter used by every production app instance."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model_id = settings.model_id
        self._model: Any | None = None
        self._load_error: str | None = None
        self._load_lock = threading.Lock()

    def status(self) -> AdapterStatus:
        if self._model is not None:
            return AdapterStatus("ready", "Qwen3-TTS is loaded and ready.", self.model_id)
        if self._load_error:
            return AdapterStatus("unavailable", self._load_error, self.model_id)
        missing = [
            name
            for name in ("torch", "qwen_tts")
            if importlib.util.find_spec(name) is None
        ]
        if missing:
            return AdapterStatus(
                "unavailable",
                "Required model runtime is not installed: " + ", ".join(missing),
                self.model_id,
            )
        return AdapterStatus(
            "cold",
            "Model runtime is installed; the model will load on first use.",
            self.model_id,
        )

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            if self._load_error:
                raise ModelUnavailableError(self._load_error)
            try:
                import torch
                from qwen_tts import Qwen3TTSModel

                if self.settings.device.lower().startswith("cuda") and not torch.cuda.is_available():
                    raise RuntimeError("CUDA is required by the configured device but is unavailable.")
                dtype = getattr(torch, self.settings.dtype, None)
                if dtype is None:
                    raise RuntimeError("Configured torch dtype is unsupported.")
                self._model = Qwen3TTSModel.from_pretrained(
                    self.model_id,
                    device_map=self.settings.device,
                    dtype=dtype,
                )
            except Exception as exc:  # External runtime failures are normalized.
                self._load_error = f"Qwen3-TTS model is unavailable: {type(exc).__name__}."
                raise ModelUnavailableError(self._load_error) from None
        return self._model

    def create_voice_prompt(self, reference_audio_path: str, reference_text: str) -> Any:
        model = self._ensure_model()
        try:
            items = model.create_voice_clone_prompt(
                ref_audio=reference_audio_path,
                ref_text=reference_text,
            )
            # Persist and infer through Qwen's documented dictionary form so
            # the cached value contains tensors and primitive containers only.
            return {
                "ref_code": [item.ref_code for item in items],
                "ref_spk_embedding": [item.ref_spk_embedding for item in items],
                "x_vector_only_mode": [item.x_vector_only_mode for item in items],
                "icl_mode": [item.icl_mode for item in items],
                "ref_text": [item.ref_text for item in items],
            }
        except Exception as exc:
            raise ModelUnavailableError(
                f"Reference voice preparation failed: {type(exc).__name__}."
            ) from None

    def synthesize(self, text: str, language: str, voice_prompt: Any) -> AudioResult:
        model = self._ensure_model()
        try:
            prompt = voice_prompt
            if isinstance(voice_prompt, dict) and "ref_text" in voice_prompt:
                from qwen_tts import VoiceClonePromptItem

                required = (
                    "ref_code",
                    "ref_spk_embedding",
                    "x_vector_only_mode",
                    "icl_mode",
                    "ref_text",
                )
                lengths = {len(voice_prompt[key]) for key in required}
                if len(lengths) != 1 or not lengths or next(iter(lengths)) < 1:
                    raise ValueError("Stored voice prompt fields are misaligned.")
                prompt = [
                    VoiceClonePromptItem(
                        ref_code=voice_prompt["ref_code"][index],
                        ref_spk_embedding=voice_prompt["ref_spk_embedding"][index],
                        x_vector_only_mode=bool(voice_prompt["x_vector_only_mode"][index]),
                        icl_mode=bool(voice_prompt["icl_mode"][index]),
                        ref_text=voice_prompt["ref_text"][index],
                    )
                    for index in range(next(iter(lengths)))
                ]
            waveforms, sample_rate = model.generate_voice_clone(
                text=text,
                language=language,
                voice_clone_prompt=prompt,
            )
            if not waveforms:
                raise RuntimeError("Model returned no waveform.")
            return AudioResult(np.asarray(waveforms[0]), int(sample_rate))
        except ModelUnavailableError:
            raise
        except Exception as exc:
            raise ModelUnavailableError(
                f"Qwen3-TTS inference failed: {type(exc).__name__}."
            ) from None
