from __future__ import annotations

import io
import json
import socket
import threading
import time
import wave

import httpx
import uvicorn
from websockets.sync.client import connect

from conftest import FakeAdapter
from qwen_tts_backend.app import create_app
from qwen_tts_backend.audio import HEADER_SIZE, HEADER_STRUCT
from qwen_tts_backend.config import Settings


def _wav() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(24000)
        target.writeframes(b"\0\0" * 1000)
    return output.getvalue()


def test_real_localhost_websocket_emits_deterministic_pcm(settings: Settings) -> None:
    app = create_app(adapter=FakeAdapter(sample_count=32), settings=settings)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    config = uvicorn.Config(app, log_level="error", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started
    try:
        response = httpx.post(
            f"http://127.0.0.1:{port}/v1/voices",
            data={"voice_id": "npc", "reference_text": "reference"},
            files={"reference_audio": ("reference.wav", _wav(), "audio/wav")},
            timeout=5,
        )
        assert response.status_code == 201, response.text
        with connect(f"ws://127.0.0.1:{port}/v1/tts/stream", open_timeout=5) as ws:
            ws.send(json.dumps({"type": "hello", "protocol_version": 1, "client_id": "localhost-e2e"}))
            assert json.loads(ws.recv())["type"] == "session.ready"
            ws.send(json.dumps({"type": "turn.start", "generation_id": "99", "voice_id": "npc", "language": "Chinese", "input_mode": "segments"}))
            assert json.loads(ws.recv()) == {"type": "turn.started", "generation_id": "99"}
            ws.send(json.dumps({"type": "segment.commit", "generation_id": "99", "segment_id": "0", "text": "localhost"}))
            assert json.loads(ws.recv())["type"] == "segment.accepted"
            ws.send(json.dumps({"type": "turn.finish", "generation_id": "99"}))
            binary = ws.recv()
            assert isinstance(binary, bytes)
            header = HEADER_STRUCT.unpack(binary[:HEADER_SIZE])
            assert header[0] == b"TTS1"
            assert header[3:6] == (99, 0, 0)
            assert json.loads(ws.recv())["type"] == "segment.completed"
            assert json.loads(ws.recv()) == {"type": "turn.completed", "generation_id": "99"}
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive()
