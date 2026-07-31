from __future__ import annotations

import asyncio
import json

import pytest

from conftest import FakeAdapter
from qwen_tts_backend.config import Settings
from qwen_tts_backend.session import StreamingSession
from qwen_tts_backend.worker import SerializedInferenceWorker, VoiceRegistry


class SlowOutputWebSocket:
    def __init__(self) -> None:
        self.incoming: asyncio.Queue[dict] = asyncio.Queue()
        self.json_events: list[dict] = []
        self.accepted = False

    async def accept(self) -> None:
        self.accepted = True

    async def receive(self) -> dict:
        return await self.incoming.get()

    async def send_json(self, payload: dict) -> None:
        self.json_events.append(payload)

    async def send_bytes(self, payload: bytes) -> None:
        await asyncio.sleep(10)

    async def close(self, code: int, reason: str) -> None:
        self.incoming.put_nowait({"type": "websocket.disconnect", "code": code, "reason": reason})


@pytest.mark.asyncio
async def test_send_timeout_cancels_blocked_receiver_and_releases_capacity() -> None:
    settings = Settings(send_timeout_seconds=0.01, max_global_jobs=2)
    adapter = FakeAdapter(sample_count=10)
    worker = SerializedInferenceWorker(adapter, max_jobs=2)
    voices = VoiceRegistry()
    voices.put("npc", {})
    websocket = SlowOutputWebSocket()
    for message in (
        {"type": "hello", "protocol_version": 1, "client_id": "slow"},
        {"type": "turn.start", "generation_id": "1", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"},
        {"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "hello"},
    ):
        websocket.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(message), "bytes": None})
    await worker.start()
    try:
        session = StreamingSession(websocket, settings, worker, voices)  # type: ignore[arg-type]
        await asyncio.wait_for(session.run(), timeout=1)
        assert websocket.accepted
        assert worker.pending_jobs == 0
    finally:
        await worker.close()


@pytest.mark.asyncio
async def test_disconnect_purges_queued_reservations_without_late_output() -> None:
    settings = Settings(max_pending_segments=2, max_global_jobs=2)
    adapter = FakeAdapter(delay=0.05, sample_count=10)
    worker = SerializedInferenceWorker(adapter, max_jobs=2)
    voices = VoiceRegistry()
    voices.put("npc", {})

    class DisconnectingSocket(SlowOutputWebSocket):
        async def send_bytes(self, payload: bytes) -> None:
            raise AssertionError("No audio may be sent after disconnect")

    websocket = DisconnectingSocket()
    for message in (
        {"type": "hello", "protocol_version": 1, "client_id": "disconnect"},
        {"type": "turn.start", "generation_id": "1", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"},
        {"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "one"},
        {"type": "segment.commit", "generation_id": "1", "segment_id": "1", "text": "two"},
        {"type": "websocket.disconnect", "code": 1000},
    ):
        if message["type"] == "websocket.disconnect":
            websocket.incoming.put_nowait(message)
        else:
            websocket.incoming.put_nowait({"type": "websocket.receive", "text": json.dumps(message), "bytes": None})
    await worker.start()
    try:
        await StreamingSession(websocket, settings, worker, voices).run()  # type: ignore[arg-type]
        await asyncio.sleep(0.08)
        assert worker.pending_jobs == 0
    finally:
        await worker.close()
