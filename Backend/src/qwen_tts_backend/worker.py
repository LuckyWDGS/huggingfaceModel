from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from .errors import QueueBackpressureError, StaleInferenceError
from .model import AudioResult, TTSModelAdapter


@dataclass(slots=True)
class _Job:
    operation: Literal["voice", "synthesize"]
    arguments: tuple[Any, ...]
    future: asyncio.Future[Any]
    is_stale: Callable[[], bool]


class SerializedInferenceWorker:
    """Globally serializes model access and owns a bounded reservation window."""

    def __init__(self, adapter: TTSModelAdapter, max_jobs: int = 64) -> None:
        self.adapter = adapter
        self._queue: asyncio.Queue[_Job | None] = asyncio.Queue(maxsize=max_jobs)
        self._task: asyncio.Task[None] | None = None
        self._max_jobs = max_jobs
        self._reserved_jobs = 0
        self._capacity_available = asyncio.Event()
        self._capacity_available.set()

    @property
    def pending_jobs(self) -> int:
        return self._reserved_jobs

    @property
    def window_remaining(self) -> int:
        return self._max_jobs - self._reserved_jobs

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="qwen-tts-inference-worker")

    async def close(self, timeout: float = 5.0) -> None:
        if self._task is None:
            return
        try:
            started = asyncio.get_running_loop().time()
            await asyncio.wait_for(self._queue.put(None), timeout=timeout)
            remaining = max(0.001, timeout - (asyncio.get_running_loop().time() - started))
            await asyncio.wait_for(self._task, timeout=remaining)
        except TimeoutError:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self._task = None

    def try_reserve(self) -> bool:
        if self._reserved_jobs >= self._max_jobs:
            self._capacity_available.clear()
            return False
        self._reserved_jobs += 1
        if self._reserved_jobs >= self._max_jobs:
            self._capacity_available.clear()
        return True

    def release_reservation(self) -> None:
        if self._reserved_jobs <= 0:
            raise RuntimeError("Inference reservation accounting underflow.")
        self._reserved_jobs -= 1
        self._capacity_available.set()

    async def wait_for_capacity(self) -> None:
        while self.window_remaining <= 0:
            await self._capacity_available.wait()
            if self.window_remaining <= 0:
                self._capacity_available.clear()

    def _enqueue_reserved(
        self,
        operation: Literal["voice", "synthesize"],
        arguments: tuple[Any, ...],
        is_stale: Callable[[], bool],
    ) -> asyncio.Future[Any]:
        if self._task is None or self._task.done():
            self.release_reservation()
            raise RuntimeError("Inference worker is not running.")
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        try:
            self._queue.put_nowait(_Job(operation, arguments, future, is_stale))
        except asyncio.QueueFull:
            self.release_reservation()
            raise RuntimeError("Reserved inference queue slot was unavailable.") from None
        return future

    def _submit(
        self,
        operation: Literal["voice", "synthesize"],
        arguments: tuple[Any, ...],
        is_stale: Callable[[], bool],
    ) -> asyncio.Future[Any]:
        if not self.try_reserve():
            raise QueueBackpressureError("The global inference queue is full.")
        return self._enqueue_reserved(operation, arguments, is_stale)

    def create_voice_prompt(self, path: str, transcript: str) -> asyncio.Future[Any]:
        return self._submit("voice", (path, transcript), lambda: False)

    def synthesize(
        self,
        text: str,
        language: str,
        voice_prompt: Any,
        is_stale: Callable[[], bool],
    ) -> asyncio.Future[AudioResult]:
        return self._submit("synthesize", (text, language, voice_prompt), is_stale)

    def synthesize_reserved(
        self,
        text: str,
        language: str,
        voice_prompt: Any,
        is_stale: Callable[[], bool],
    ) -> asyncio.Future[AudioResult]:
        return self._enqueue_reserved("synthesize", (text, language, voice_prompt), is_stale)

    async def _run(self) -> None:
        while True:
            job = await self._queue.get()
            if job is None:
                self._queue.task_done()
                break
            try:
                if job.is_stale():
                    raise StaleInferenceError()
                if job.operation == "voice":
                    result = await asyncio.to_thread(self.adapter.create_voice_prompt, *job.arguments)
                else:
                    result = await asyncio.to_thread(self.adapter.synthesize, *job.arguments)
                if job.is_stale():
                    raise StaleInferenceError()
            except Exception as exc:
                if not job.future.done():
                    job.future.set_exception(exc)
            else:
                if not job.future.done():
                    job.future.set_result(result)
            finally:
                self.release_reservation()
                self._queue.task_done()


class VoiceRegistry:
    def __init__(self, max_entries: int = 32) -> None:
        self._prompts: OrderedDict[str, Any] = OrderedDict()
        self._max_entries = max_entries

    def contains(self, voice_id: str) -> bool:
        return voice_id in self._prompts

    def get(self, voice_id: str) -> Any:
        prompt = self._prompts.pop(voice_id)
        self._prompts[voice_id] = prompt
        return prompt

    def lookup(self, voice_id: str) -> Any:
        """Return a prompt without changing its LRU position."""
        return self._prompts[voice_id]

    def delete(self, voice_id: str) -> Any:
        """Remove exactly one prompt without reordering the remaining entries."""
        return self._prompts.pop(voice_id)

    def put(self, voice_id: str, prompt: Any) -> tuple[str, ...]:
        self._prompts.pop(voice_id, None)
        self._prompts[voice_id] = prompt
        evicted: list[str] = []
        while len(self._prompts) > self._max_entries:
            evicted_id, _ = self._prompts.popitem(last=False)
            evicted.append(evicted_id)
        return tuple(evicted)

    @property
    def count(self) -> int:
        return len(self._prompts)

    def voice_ids(self) -> tuple[str, ...]:
        """Return a side-effect-free LRU-order snapshot of registered IDs."""
        return tuple(self._prompts.keys())
