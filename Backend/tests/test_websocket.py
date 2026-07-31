from __future__ import annotations

import io
import wave

from fastapi.testclient import TestClient

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.audio import FLAG_BEGIN, FLAG_END, HEADER_SIZE, HEADER_STRUCT
from qwen_tts_backend.config import Settings


def _wav_bytes() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\x00\x00" * 2400)
    return stream.getvalue()


def _client(adapter: FakeAdapter, settings: Settings) -> TestClient:
    return TestClient(create_app(adapter=adapter, settings=settings))


def _register(client: TestClient) -> None:
    response = client.post(
        "/v1/voices",
        data={"voice_id": "npc", "reference_text": "reference"},
        files={"reference_audio": ("voice.wav", _wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 201


def _hello(ws) -> dict:
    ws.send_json({"type": "hello", "protocol_version": 1, "client_id": "test"})
    event = ws.receive_json()
    assert event["type"] == "session.ready"
    return event


def test_segment_flow_exact_order_and_string_ids(settings: Settings) -> None:
    adapter = FakeAdapter(sample_count=9000)
    with _client(adapter, settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            ready = _hello(ws)
            assert ready["limits"]["max_segment_utf8_bytes"] == 2048
            ws.send_json({"type": "turn.start", "generation_id": "42", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            assert ws.receive_json() == {"type": "turn.started", "generation_id": "42"}
            ws.send_json({"type": "segment.commit", "generation_id": "42", "segment_id": "0", "text": "你好。"})
            accepted = ws.receive_json()
            assert accepted["type"] == "segment.accepted"
            assert accepted["segment_id"] == "0"
            ws.send_json({"type": "turn.finish", "generation_id": "42"})
            chunks = []
            while True:
                message = ws.receive()
                if message.get("bytes") is not None:
                    chunks.append(message["bytes"])
                    continue
                event = __import__("json").loads(message["text"])
                if event["type"] == "segment.completed":
                    assert event["pending_segments"] == 0
                    assert event["elapsed_ms"] >= event["inference_ms"] >= 0
                    continue
                assert event == {"type": "turn.completed", "generation_id": "42"}
                break
            assert len(chunks) == 3
            headers = [HEADER_STRUCT.unpack(chunk[:HEADER_SIZE]) for chunk in chunks]
            assert [header[5] for header in headers] == [0, 1, 2]
            assert headers[0][2] == FLAG_BEGIN
            assert headers[-1][2] == FLAG_END
            assert all(header[3] == 42 and header[4] == 0 for header in headers)


def test_json_number_ids_are_rejected(settings: Settings) -> None:
    with _client(FakeAdapter(), settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json({"type": "turn.start", "generation_id": 42, "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["code"] == "invalid_field"


def test_backpressure_retry_does_not_consume_segment_id(settings: Settings) -> None:
    settings.max_pending_segments = 1
    adapter = FakeAdapter(delay=0.05, sample_count=50)
    with _client(adapter, settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json({"type": "turn.start", "generation_id": "1", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            ws.receive_json()
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "one"})
            assert ws.receive_json()["type"] == "segment.accepted"
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "1", "text": "two"})
            assert ws.receive_json()["type"] == "backpressure"
            rejected = ws.receive_json()
            assert rejected["type"] == "segment.rejected"
            assert rejected["segment_id"] == "1"
            assert rejected["code"] == "queue_full"
            # First segment emits one binary frame then its completion reopens the window.
            assert ws.receive()["bytes"] is not None
            assert ws.receive_json()["type"] == "segment.completed"
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "1", "text": "two"})
            assert ws.receive_json()["type"] == "segment.accepted"


def test_cancel_during_inference_emits_no_late_audio(settings: Settings) -> None:
    adapter = FakeAdapter(delay=0.1, sample_count=100)
    with _client(adapter, settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json({"type": "turn.start", "generation_id": "10", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            ws.receive_json()
            ws.send_json({"type": "segment.commit", "generation_id": "10", "segment_id": "0", "text": "old"})
            ws.receive_json()
            ws.send_json({"type": "segment.commit", "generation_id": "10", "segment_id": "1", "text": "also old"})
            ws.receive_json()
            ws.send_json({"type": "turn.cancel", "generation_id": "10"})
            assert ws.receive_json() == {"type": "turn.cancelled", "generation_id": "10"}
            ws.send_json({"type": "turn.cancel", "generation_id": "10"})
            repeated = ws.receive_json()
            assert repeated["type"] == "error" and repeated["code"] == "turn_closed"
            ws.send_json({"type": "turn.start", "generation_id": "11", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            assert ws.receive_json() == {"type": "turn.started", "generation_id": "11"}
            ws.send_json({"type": "ping", "nonce": "still-alive"})
            assert ws.receive_json() == {"type": "pong", "nonce": "still-alive"}
            ws.send_json({"type": "segment.commit", "generation_id": "11", "segment_id": "0", "text": "new"})
            assert ws.receive_json()["type"] == "segment.accepted"
            ws.send_json({"type": "turn.finish", "generation_id": "11"})
            frame = ws.receive_bytes()
            assert HEADER_STRUCT.unpack(frame[:HEADER_SIZE])[3] == 11
            assert ws.receive_json()["type"] == "segment.completed"
            assert ws.receive_json() == {"type": "turn.completed", "generation_id": "11"}
        assert client.app.state.worker.pending_jobs == 0


def test_delta_mode_and_uncommitted_finish_validation(settings: Settings) -> None:
    with _client(FakeAdapter(sample_count=10), settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json({"type": "turn.start", "generation_id": "7", "voice_id": "npc", "language": "Chinese", "input_mode": "delta"})
            ws.receive_json()
            ws.send_json({"type": "text.append", "generation_id": "7", "sequence": "0", "text": "你好"})
            ws.send_json({"type": "turn.finish", "generation_id": "7"})
            assert ws.receive_json()["code"] == "uncommitted_text"
            ws.send_json({"type": "text.commit", "generation_id": "7", "segment_id": "0"})
            assert ws.receive_json()["type"] == "segment.accepted"


def test_deleting_voice_does_not_break_active_turn(settings: Settings) -> None:
    adapter = FakeAdapter(sample_count=10)
    with _client(adapter, settings) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json(
                {
                    "type": "turn.start",
                    "generation_id": "20",
                    "voice_id": "npc",
                    "language": "Chinese",
                    "input_mode": "segments",
                }
            )
            assert ws.receive_json() == {
                "type": "turn.started",
                "generation_id": "20",
            }

            assert client.delete("/v1/voices/npc").status_code == 204
            ws.send_json(
                {
                    "type": "segment.commit",
                    "generation_id": "20",
                    "segment_id": "0",
                    "text": "active turn keeps its prompt",
                }
            )
            assert ws.receive_json()["type"] == "segment.accepted"
            ws.send_json({"type": "turn.finish", "generation_id": "20"})
            assert ws.receive_bytes()
            assert ws.receive_json()["type"] == "segment.completed"
            assert ws.receive_json() == {
                "type": "turn.completed",
                "generation_id": "20",
            }

            ws.send_json(
                {
                    "type": "turn.start",
                    "generation_id": "21",
                    "voice_id": "npc",
                    "language": "Chinese",
                    "input_mode": "segments",
                }
            )
            rejected = ws.receive_json()
            assert rejected["type"] == "error"
            assert rejected["code"] == "voice_not_found"
            assert rejected["generation_id"] == "21"

        assert adapter.synthesis_calls[0][0] == "active turn keeps its prompt"
