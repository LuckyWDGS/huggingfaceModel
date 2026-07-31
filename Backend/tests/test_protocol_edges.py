from __future__ import annotations

import io
import json
import threading
import wave
from concurrent.futures import CancelledError

import numpy as np
from fastapi.testclient import TestClient

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.audio import HEADER_SIZE, HEADER_STRUCT
from qwen_tts_backend.config import Settings
from qwen_tts_backend.model import AdapterStatus, AudioResult


def _wav() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\0\0" * 1000)
    return stream.getvalue()


def _register(client: TestClient) -> None:
    response = client.post(
        "/v1/voices",
        data={"voice_id": "npc", "reference_text": "reference"},
        files={"reference_audio": ("reference.wav", _wav(), "audio/wav")},
    )
    assert response.status_code == 201


def _hello(ws) -> None:
    ws.send_json({"type": "hello", "protocol_version": 1, "client_id": "edges"})
    assert ws.receive_json()["type"] == "session.ready"


def _start(ws, generation: str, mode: str = "segments") -> None:
    ws.send_json({"type": "turn.start", "generation_id": generation, "voice_id": "npc", "language": "Chinese", "input_mode": mode})
    assert ws.receive_json() == {"type": "turn.started", "generation_id": generation}


def test_hello_order_duplicate_malformed_and_oversized_frames(settings: Settings) -> None:
    settings.max_control_frame_utf8_bytes = 1024
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        with client.websocket_connect("/v1/tts/stream") as ws:
            ws.send_json({"type": "ping", "nonce": "early"})
            assert ws.receive_json()["code"] == "hello_required"
            ws.send_text("not-json")
            assert ws.receive_json()["code"] == "invalid_json"
            _hello(ws)
            ws.send_json({"type": "hello", "protocol_version": 1, "client_id": "again"})
            assert ws.receive_json()["code"] == "duplicate_hello"
            ws.send_text(json.dumps({"type": "ping", "padding": "x" * 2000}))
            assert ws.receive_json()["code"] == "control_frame_too_large"


def test_uint64_string_precision_and_monotonicity(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            precise = "9007199254740993"
            _start(ws, precise)
            ws.send_json({"type": "turn.finish", "generation_id": precise})
            assert ws.receive_json() == {"type": "turn.completed", "generation_id": precise}
            ws.send_json({"type": "turn.start", "generation_id": precise, "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            assert ws.receive_json()["code"] == "stale_generation"
            ws.send_json({"type": "turn.start", "generation_id": "09007199254740994", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"})
            assert ws.receive_json()["code"] == "invalid_field"
            _start(ws, "18446744073709551615")


def test_cjk_emoji_utf8_and_codepoint_limits_are_both_enforced(settings: Settings) -> None:
    settings.max_segment_utf8_bytes = 8
    settings.max_segment_codepoints = 2
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            _start(ws, "1")
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "😀😀😀"})
            rejected = ws.receive_json()
            assert rejected["type"] == "segment.rejected"
            assert rejected["code"] == "segment_too_long"
            # Rejection does not consume id zero.
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "你😀"})
            assert ws.receive_json()["type"] == "segment.accepted"


def test_delta_sequence_gap_and_input_mode_mixing(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            _start(ws, "1", "delta")
            ws.send_json({"type": "text.append", "generation_id": "1", "sequence": "1", "text": "gap"})
            assert ws.receive_json()["code"] == "invalid_sequence"
            ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "mixed"})
            assert ws.receive_json()["code"] == "wrong_input_mode"


def test_inference_failure_terminates_all_owned_segments_and_next_turn_recovers(settings: Settings) -> None:
    class FailsOnce(FakeAdapter):
        def __init__(self) -> None:
            super().__init__(delay=0.02, sample_count=20)
            self.failed = False

        def synthesize(self, text: str, language: str, voice_prompt: object) -> AudioResult:
            if not self.failed:
                import time

                self.failed = True
                time.sleep(0.05)
                raise RuntimeError("private details must not escape")
            return AudioResult(np.zeros(20, dtype=np.float32), 24000)

    with TestClient(create_app(adapter=FailsOnce(), settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            _start(ws, "1")
            for segment_id in ("0", "1"):
                ws.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": segment_id, "text": "owned"})
                assert ws.receive_json()["type"] == "segment.accepted"
            failed = [ws.receive_json(), ws.receive_json(), ws.receive_json()]
            assert [event["type"] for event in failed] == ["segment.failed", "segment.failed", "turn.failed"]
            assert [event["segment_id"] for event in failed[:2]] == ["0", "1"]
            assert all("private" not in event["message"] for event in failed)
            _start(ws, "2")
            ws.send_json({"type": "segment.commit", "generation_id": "2", "segment_id": "0", "text": "recovered"})
            assert ws.receive_json()["type"] == "segment.accepted"
            ws.send_json({"type": "turn.finish", "generation_id": "2"})
            binary = ws.receive_bytes()
            assert HEADER_STRUCT.unpack(binary[:HEADER_SIZE])[3] == 2
            assert ws.receive_json()["type"] == "segment.completed"
            assert ws.receive_json() == {"type": "turn.completed", "generation_id": "2"}


def test_two_websocket_clients_share_one_global_model_lane(settings: Settings) -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    class Tracking(FakeAdapter):
        def synthesize(self, text: str, language: str, voice_prompt: object) -> AudioResult:
            nonlocal active, peak
            import time

            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.04)
            with lock:
                active -= 1
            return AudioResult(np.zeros(10, dtype=np.float32), 24000)

    with TestClient(create_app(adapter=Tracking(), settings=settings)) as client:
        _register(client)
        errors: list[BaseException] = []

        def run_one(generation: str) -> None:
            try:
                with client.websocket_connect("/v1/tts/stream") as ws:
                    _hello(ws)
                    _start(ws, generation)
                    ws.send_json({"type": "segment.commit", "generation_id": generation, "segment_id": "0", "text": generation})
                    assert ws.receive_json()["type"] == "segment.accepted"
                    assert ws.receive_bytes()
                    assert ws.receive_json()["type"] == "segment.completed"
            except CancelledError:
                # Starlette's in-process WebSocket portal can cancel cleanup
                # after every asserted exchange has completed.
                pass
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=run_one, args=(str(index + 1),)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
            assert not thread.is_alive()
        assert not errors
        assert peak == 1


def test_cold_health_is_live_but_not_ready(settings: Settings) -> None:
    class Cold(FakeAdapter):
        def status(self) -> AdapterStatus:
            return AdapterStatus("cold", "Not loaded.", self.model_id)

    with TestClient(create_app(adapter=Cold(), settings=settings)) as client:
        body = client.get("/health").json()
        assert body["live"] is True
        assert body["ready"] is False


def test_client_paths_and_urls_are_not_voice_registration_inputs(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        for value in ("C:/private/voice.wav", "https://example.invalid/voice.wav"):
            response = client.post(
                "/v1/voices",
                json={"voice_id": "npc", "reference_text": "text", "reference_audio_path": value},
            )
            assert response.status_code == 422


def test_global_backpressure_advertises_retry_and_reopens_window(settings: Settings) -> None:
    settings.max_global_jobs = 1
    adapter = FakeAdapter(delay=0.08, sample_count=10)
    with TestClient(create_app(adapter=adapter, settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as first, client.websocket_connect("/v1/tts/stream") as second:
            _hello(first)
            _hello(second)
            _start(first, "1")
            _start(second, "2")
            first.send_json({"type": "segment.commit", "generation_id": "1", "segment_id": "0", "text": "first"})
            assert first.receive_json()["type"] == "segment.accepted"
            second.send_json({"type": "segment.commit", "generation_id": "2", "segment_id": "0", "text": "second"})
            paused = second.receive_json()
            rejected = second.receive_json()
            assert paused["type"] == "backpressure" and paused["window_remaining"] == 0
            assert paused["retry_after_ms"] == 100
            assert rejected["type"] == "segment.rejected" and rejected["segment_id"] == "0"
            assert rejected["retry_after_ms"] == 100
            assert first.receive_bytes()
            assert first.receive_json()["type"] == "segment.completed"
            resumed = second.receive_json()
            assert resumed["type"] == "backpressure" and resumed["window_remaining"] > 0
            second.send_json({"type": "segment.commit", "generation_id": "2", "segment_id": "0", "text": "second"})
            assert second.receive_json()["type"] == "segment.accepted"


def test_unknown_voice_error_is_generation_scoped_and_connection_recovers(settings: Settings) -> None:
    with TestClient(create_app(adapter=FakeAdapter(), settings=settings)) as client:
        _register(client)
        with client.websocket_connect("/v1/tts/stream") as ws:
            _hello(ws)
            ws.send_json({"type": "turn.start", "generation_id": "5", "voice_id": "missing", "language": "Chinese", "input_mode": "segments"})
            rejected = ws.receive_json()
            assert rejected["code"] == "voice_not_found"
            assert rejected["generation_id"] == "5"
            _start(ws, "6")
            ws.send_json({"type": "turn.cancel", "generation_id": "6"})
            assert ws.receive_json() == {"type": "turn.cancelled", "generation_id": "6"}
            ws.send_json({"type": "turn.cancel", "generation_id": "6"})
            assert ws.receive_json()["code"] == "turn_closed"
