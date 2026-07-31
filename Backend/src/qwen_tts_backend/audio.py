from __future__ import annotations

import io
import struct
import wave
from collections.abc import Iterator

import numpy as np

MAGIC = b"TTS1"
PROTOCOL_VERSION = 1
HEADER_STRUCT = struct.Struct("<4sHHQIIIHHI")
HEADER_SIZE = HEADER_STRUCT.size
FLAG_BEGIN = 1
FLAG_END = 2


def _mono_float32(samples: np.ndarray) -> np.ndarray:
    array = np.asarray(samples)
    if array.ndim == 0:
        array = array.reshape(1)
    elif array.ndim == 2:
        # Qwen normally returns mono. Accept either samples/channels or
        # channels/samples and downmix defensively.
        axis = 1 if array.shape[1] <= 8 else 0
        array = array.mean(axis=axis)
    elif array.ndim > 2:
        raise ValueError("Audio samples must be one- or two-dimensional.")

    if np.issubdtype(array.dtype, np.integer):
        info = np.iinfo(array.dtype)
        scale = float(max(abs(info.min), info.max))
        array = array.astype(np.float32) / scale
    else:
        array = array.astype(np.float32, copy=False)
    return np.nan_to_num(array, nan=0.0, posinf=1.0, neginf=-1.0)


def resample_mono(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    mono = _mono_float32(samples)
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Sample rates must be positive.")
    if source_rate == target_rate or mono.size == 0:
        return mono
    output_size = max(1, int(round(mono.size * target_rate / source_rate)))
    source_positions = np.arange(mono.size, dtype=np.float64)
    target_positions = np.linspace(0, mono.size - 1, output_size, dtype=np.float64)
    return np.interp(target_positions, source_positions, mono).astype(np.float32)


def to_pcm16(samples: np.ndarray, source_rate: int = 24000, target_rate: int = 24000) -> bytes:
    mono = resample_mono(samples, source_rate, target_rate)
    clipped = np.clip(mono, -1.0, 1.0)
    # Preserve both endpoints of signed PCM16 without wrapping +1.0.
    scaled = np.where(clipped < 0, clipped * 32768.0, clipped * 32767.0)
    return np.rint(scaled).astype("<i2", copy=False).tobytes()


def iter_audio_frames(
    pcm: bytes,
    generation_id: int,
    segment_id: int,
    *,
    chunk_samples: int = 4096,
    sample_rate: int = 24000,
) -> Iterator[bytes]:
    if len(pcm) % 2:
        raise ValueError("PCM16 payload length must be even.")
    chunk_bytes = chunk_samples * 2
    if chunk_bytes <= 0:
        raise ValueError("Chunk size must be positive.")
    if not pcm:
        return
    chunks = (len(pcm) + chunk_bytes - 1) // chunk_bytes
    for chunk_id in range(chunks):
        payload = pcm[chunk_id * chunk_bytes : (chunk_id + 1) * chunk_bytes]
        flags = 0
        if chunk_id == 0:
            flags |= FLAG_BEGIN
        if chunk_id == chunks - 1:
            flags |= FLAG_END
        header = HEADER_STRUCT.pack(
            MAGIC,
            PROTOCOL_VERSION,
            flags,
            generation_id,
            segment_id,
            chunk_id,
            sample_rate,
            1,
            16,
            len(payload),
        )
        yield header + payload


def pcm16_wav(pcm: bytes, sample_rate: int = 24000) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm)
    return output.getvalue()
