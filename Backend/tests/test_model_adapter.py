from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from qwen_tts_backend.config import Settings
from qwen_tts_backend.model import QwenTTSAdapter


@dataclass
class FakePromptItem:
    ref_code: object
    ref_spk_embedding: object
    x_vector_only_mode: bool
    icl_mode: bool
    ref_text: str | None


class FakeQwenModel:
    def __init__(self) -> None:
        self.received_prompt = None

    def create_voice_clone_prompt(self, ref_audio: str, ref_text: str):
        del ref_audio
        return [FakePromptItem("codes", "embedding", False, True, ref_text)]

    def generate_voice_clone(self, **kwargs):
        self.received_prompt = kwargs["voice_clone_prompt"]
        return [np.zeros(16, dtype=np.float32)], 24000


def test_real_adapter_preserves_reference_text_and_rebuilds_prompt_items(monkeypatch) -> None:
    fake_prompt_type = type("VoiceClonePromptItem", (), {"__init__": lambda self, **values: self.__dict__.update(values)})
    monkeypatch.setattr("qwen_tts.VoiceClonePromptItem", fake_prompt_type)
    model = FakeQwenModel()
    adapter = QwenTTSAdapter(Settings())
    adapter._model = model

    prompt = adapter.create_voice_prompt("reference.wav", "准确参考文本")
    assert prompt["ref_text"] == ["准确参考文本"]

    result = adapter.synthesize("新台词", "Chinese", prompt)
    assert result.sample_rate == 24000
    assert result.samples.shape == (16,)
    assert isinstance(model.received_prompt, list)
    assert model.received_prompt[0].ref_text == "准确参考文本"
    assert model.received_prompt[0].ref_code == "codes"
