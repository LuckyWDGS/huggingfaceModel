from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest

from conftest import FakeAdapter
from qwen_tts_backend.errors import QueueBackpressureError, StaleInferenceError
from qwen_tts_backend.model import AdapterStatus, AudioResult
from qwen_tts_backend.worker import SerializedInferenceWorker


@pytest.mark.asyncio
async def test_worker_serializes_model_calls() -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    class TrackingAdapter(FakeAdapter):
        def synthesize(self, text: str, language: str, voice_prompt: object) -> AudioResult:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)
            with lock:
                active -= 1
            return AudioResult(np.zeros(8, dtype=np.float32), 24000)

    worker = SerializedInferenceWorker(TrackingAdapter(), max_jobs=8)
    await worker.start()
    try:
        futures = [worker.synthesize(str(index), "Chinese", {}, lambda: False) for index in range(4)]
        await asyncio.gather(*futures)
    finally:
        await worker.close()
    assert peak == 1


@pytest.mark.asyncio
async def test_worker_drops_stale_result_after_non_preemptible_call() -> None:
    stale = False
    worker = SerializedInferenceWorker(FakeAdapter(delay=0.04), max_jobs=2)
    await worker.start()
    try:
        future = worker.synthesize("old", "Chinese", {}, lambda: stale)
        await asyncio.sleep(0.01)
        stale = True
        with pytest.raises(StaleInferenceError):
            await future
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_worker_has_bounded_global_queue() -> None:
    adapter = FakeAdapter(delay=0.1)
    worker = SerializedInferenceWorker(adapter, max_jobs=1)
    await worker.start()
    try:
        first = worker.synthesize("one", "Chinese", {}, lambda: False)
        with pytest.raises(QueueBackpressureError):
            worker.synthesize("two", "Chinese", {}, lambda: False)
        await first
    finally:
        await worker.close()
