from __future__ import annotations

import struct

import numpy as np
import pytest

from qwen_tts_backend.audio import (
    FLAG_BEGIN,
    FLAG_END,
    HEADER_SIZE,
    HEADER_STRUCT,
    iter_audio_frames,
    resample_mono,
    to_pcm16,
)


def test_binary_header_is_exactly_protocol_v1_layout() -> None:
    assert HEADER_SIZE == 36
    pcm = b"\x01\x00" * 5
    [frame] = list(iter_audio_frames(pcm, 0x1122334455667788, 7, chunk_samples=8))
    fields = HEADER_STRUCT.unpack(frame[:HEADER_SIZE])
    assert fields == (
        b"TTS1",
        1,
        FLAG_BEGIN | FLAG_END,
        0x1122334455667788,
        7,
        0,
        24000,
        1,
        16,
        len(pcm),
    )
    assert frame[HEADER_SIZE:] == pcm


def test_audio_frames_have_ordered_chunks_and_edge_flags() -> None:
    frames = list(iter_audio_frames(b"\x00\x00" * 9, 1, 2, chunk_samples=4))
    assert len(frames) == 3
    headers = [HEADER_STRUCT.unpack(frame[:HEADER_SIZE]) for frame in frames]
    assert [header[5] for header in headers] == [0, 1, 2]
    assert [header[2] for header in headers] == [FLAG_BEGIN, 0, FLAG_END]
    assert [header[-1] for header in headers] == [8, 8, 2]


def test_pcm_conversion_clips_endpoints_and_normalizes_special_values() -> None:
    pcm = to_pcm16(np.array([-2.0, -1.0, 0.0, 1.0, 2.0, np.nan, np.inf]))
    assert struct.unpack("<7h", pcm) == (-32768, -32768, 0, 32767, 32767, 0, 32767)


def test_resampling_preserves_duration_approximately() -> None:
    source = np.linspace(-1, 1, 16000, dtype=np.float32)
    output = resample_mono(source, 16000, 24000)
    assert len(output) == 24000
    assert output[0] == pytest.approx(-1.0)
    assert output[-1] == pytest.approx(1.0)


def test_invalid_pcm_or_sample_rate_is_rejected() -> None:
    with pytest.raises(ValueError, match="even"):
        list(iter_audio_frames(b"x", 1, 1))
    with pytest.raises(ValueError, match="positive"):
        resample_mono(np.zeros(10), 0, 24000)


@pytest.mark.parametrize(("samples", "frames"), [(0, 0), (3, 1), (4, 1), (5, 2)])
def test_chunk_boundary_frame_counts(samples: int, frames: int) -> None:
    assert len(list(iter_audio_frames(b"\0\0" * samples, 1, 0, chunk_samples=4))) == frames
