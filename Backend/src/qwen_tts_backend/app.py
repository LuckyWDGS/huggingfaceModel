from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import time
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile, WebSocket, status
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .audio import pcm16_wav, to_pcm16
from .config import Settings
from .errors import BackendError, QueueBackpressureError, VoiceNotFoundError
from .model import QwenTTSAdapter, TTSModelAdapter
from .session import StreamingSession
from .worker import SerializedInferenceWorker, VoiceRegistry
from .voice_store import RestoreReport, StoreDiagnostic, VoiceStore

LOGGER = logging.getLogger(__name__)


class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    text: str = Field(min_length=1, max_length=512)
    language: str = Field(default="Chinese", min_length=1, max_length=64)

    @field_validator("text", "language")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value cannot be blank")
        return value.strip()


class VoiceListItem(BaseModel):
    voice_id: str


class VoiceListResponse(BaseModel):
    count: int
    voices: list[VoiceListItem]


class VoiceDetail(BaseModel):
    voice_id: str
    created_at: str | None = None
    updated_at: str | None = None
    persisted: bool


class ConnectionLimiter:
    def __init__(self, maximum: int) -> None:
        self.maximum = maximum
        self.active = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> bool:
        async with self._lock:
            if self.active >= self.maximum:
                return False
            self.active += 1
            return True

    async def release(self) -> None:
        async with self._lock:
            self.active = max(0, self.active - 1)


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, QueueBackpressureError):
        code = status.HTTP_429_TOO_MANY_REQUESTS
    elif isinstance(exc, VoiceNotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, BackendError):
        code = status.HTTP_503_SERVICE_UNAVAILABLE
    else:
        code = status.HTTP_500_INTERNAL_SERVER_ERROR
    return HTTPException(
        status_code=code,
        detail={
            "code": exc.code if isinstance(exc, BackendError) else "internal_error",
            "message": str(exc) if isinstance(exc, BackendError) else "TTS backend request failed.",
            "retryable": exc.retryable if isinstance(exc, BackendError) else False,
        },
    )


def _validate_wav(path: Path, settings: Settings) -> None:
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frames = source.getnframes()
            compression = source.getcomptype()
    except (wave.Error, EOFError):
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_reference_audio", "message": "Upload must be a valid WAV file.", "retryable": False},
        ) from None
    duration = frames / sample_rate if sample_rate else float("inf")
    if (
        channels not in (1, 2)
        or sample_width not in (1, 2, 3, 4)
        or not 8000 <= sample_rate <= 96000
        or compression != "NONE"
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "unsupported_reference_audio", "message": "WAV audio format is unsupported.", "retryable": False},
        )
    if frames == 0 or duration > settings.max_reference_duration_seconds:
        raise HTTPException(
            status_code=422,
            detail={"code": "reference_audio_duration", "message": "WAV duration is empty or exceeds the limit.", "retryable": False},
        )


def create_app(*, adapter: TTSModelAdapter | None = None, settings: Settings | None = None) -> FastAPI:
    service_settings = settings or Settings()
    model_adapter = adapter or QwenTTSAdapter(service_settings)
    voices = VoiceRegistry(service_settings.max_cached_voices)
    worker = SerializedInferenceWorker(model_adapter, service_settings.max_global_jobs)
    connections = ConnectionLimiter(service_settings.max_connections)
    voice_store = (
        VoiceStore(
            service_settings.voice_store,
            service_settings.model_id,
            service_settings.max_voice_store_file_bytes,
        )
        if service_settings.voice_store_enabled
        else None
    )
    store_state: dict[str, RestoreReport] = {"report": RestoreReport()}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await worker.start()
        try:
            if voice_store is not None:
                try:
                    recovered, report = voice_store.restore(
                        service_settings.max_cached_voices
                    )
                    for voice_id, prompt, _metadata in recovered:
                        voices.put(voice_id, prompt)
                    report.restored = voices.count
                    store_state["report"] = report
                except Exception as exc:
                    LOGGER.warning("Voice store recovery is unavailable: %s", type(exc).__name__)
                    store_state["report"] = RestoreReport(
                        skipped=1,
                        diagnostics=[
                            StoreDiagnostic(
                                file="<voice-store>",
                                code="voice_store_unavailable",
                                message="Voice store recovery is unavailable.",
                            )
                        ],
                    )
            yield
        finally:
            await worker.close(service_settings.shutdown_timeout_seconds)

    app = FastAPI(title="Qwen3-TTS Backend", version="0.1.0", lifespan=lifespan)
    app.state.settings = service_settings
    app.state.adapter = model_adapter
    app.state.worker = worker
    app.state.voices = voices
    app.state.voice_store = voice_store

    @app.get("/health")
    async def health() -> dict[str, Any]:
        model_status = model_adapter.status()
        return {
            "live": True,
            "ready": model_status.state == "ready",
            "model": {
                "state": model_status.state,
                "message": model_status.message,
                "model_id": model_status.model_id,
            },
            "voices_cached": voices.count,
            "pending_inference_jobs": worker.pending_jobs,
            "active_connections": connections.active,
            "audio": {"format": "pcm_s16le", "sample_rate": 24000, "channels": 1, "bits_per_sample": 16},
            "voice_store": store_state["report"].as_dict(voice_store is not None),
        }

    @app.post("/v1/voices", status_code=status.HTTP_201_CREATED)
    async def register_voice(
        voice_id: str = Form(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$"),
        reference_text: str = Form(min_length=1, max_length=4096),
        reference_audio: UploadFile = File(),
    ) -> dict[str, Any]:
        if not reference_text.strip():
            raise HTTPException(status_code=422, detail={"code": "blank_reference_text", "message": "Reference transcript is blank.", "retryable": False})
        suffix = ".wav"
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="qwen-tts-reference-", suffix=suffix, delete=False) as target:
                temporary_path = Path(target.name)
                total = 0
                while chunk := await reference_audio.read(1024 * 1024):
                    total += len(chunk)
                    if total > service_settings.max_reference_upload_bytes:
                        raise HTTPException(status_code=413, detail={"code": "reference_upload_too_large", "message": "Reference upload exceeds the configured bound.", "retryable": False})
                    target.write(chunk)
            _validate_wav(temporary_path, service_settings)
            prompt = await worker.create_voice_prompt(str(temporary_path), reference_text.strip())
            if voice_store is not None:
                try:
                    voice_store.save(voice_id, prompt)
                except Exception as exc:
                    LOGGER.warning("Voice prompt persistence failed for %s: %s", voice_id, type(exc).__name__)
                    raise BackendError("Voice prompt persistence failed.") from None
            for evicted_id in voices.put(voice_id, prompt):
                if voice_store is not None:
                    try:
                        voice_store.delete(evicted_id)
                    except OSError:
                        LOGGER.warning("Could not remove evicted voice prompt %s", evicted_id)
                        store_state["report"].add_diagnostic(
                            StoreDiagnostic(
                                file=f"{evicted_id}.voice.pt",
                                code="voice_store_cleanup_failed",
                                message="An evicted voice file could not be removed.",
                            )
                        )
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from None
        finally:
            await reference_audio.close()
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass
        return {"voice_id": voice_id, "cached": True}

    @app.get("/v1/voices", response_model=VoiceListResponse)
    async def list_voices() -> VoiceListResponse:
        voice_ids = voices.voice_ids()
        return VoiceListResponse(
            count=len(voice_ids),
            voices=[VoiceListItem(voice_id=voice_id) for voice_id in voice_ids],
        )

    def voice_detail(voice_id: str) -> VoiceDetail:
        try:
            voices.lookup(voice_id)
        except KeyError:
            raise _http_error(
                VoiceNotFoundError("The requested voice is not registered.")
            ) from None
        metadata = voice_store.metadata(voice_id) if voice_store is not None else None
        return VoiceDetail(
            voice_id=voice_id,
            created_at=metadata.get("created_at") if metadata is not None else None,
            updated_at=metadata.get("updated_at") if metadata is not None else None,
            persisted=metadata is not None,
        )

    @app.get("/v1/voices/{voice_id}", response_model=VoiceDetail)
    async def get_voice(voice_id: str) -> VoiceDetail:
        # Registry membership checks and metadata reads intentionally do not
        # count as synthesis use and therefore must not alter LRU order.
        return voice_detail(voice_id)

    @app.delete("/v1/voices/{voice_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_voice(voice_id: str) -> Response:
        if not voices.contains(voice_id):
            raise _http_error(
                VoiceNotFoundError("The requested voice is not registered.")
            )
        # Delete durable state first. If that fails, memory remains untouched,
        # so a failed request cannot silently revive the voice after restart.
        if voice_store is not None:
            try:
                voice_store.delete(voice_id)
            except Exception as exc:
                LOGGER.warning(
                    "Voice prompt deletion failed for %s: %s",
                    voice_id,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "voice_delete_failed",
                        "message": "The voice could not be deleted from persistent storage.",
                        "retryable": True,
                    },
                ) from None
        voices.delete(voice_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post("/v1/tts")
    async def synthesize(request: TTSRequest) -> Response:
        request_started_at = time.perf_counter()
        if not voices.contains(request.voice_id):
            raise _http_error(VoiceNotFoundError("The requested voice is not registered."))
        if len(request.text.encode("utf-8")) > service_settings.max_segment_utf8_bytes:
            raise HTTPException(
                status_code=422,
                detail={"code": "text_too_long", "message": "Text exceeds the UTF-8 byte limit.", "retryable": False},
            )
        try:
            result = await worker.synthesize(request.text, request.language, voices.get(request.voice_id), lambda: False)
            pcm = to_pcm16(result.samples, result.sample_rate, 24000)
            if not pcm or len(pcm) > service_settings.max_segment_pcm_bytes:
                raise BackendError("Generated audio is empty or exceeds the output bound.")
        except Exception as exc:
            raise _http_error(exc) from None
        return Response(
            content=pcm16_wav(pcm, 24000),
            media_type="audio/wav",
            headers={
                "X-Audio-Sample-Rate": "24000",
                "X-Audio-Channels": "1",
                "X-Audio-Bits-Per-Sample": "16",
                "X-TTS-Elapsed-Ms": str(
                    round((time.perf_counter() - request_started_at) * 1000, 3)
                ),
            },
        )

    @app.websocket("/v1/tts/stream")
    async def websocket_tts(websocket: WebSocket) -> None:
        if not await connections.acquire():
            await websocket.close(code=1013, reason="Connection limit reached")
            return
        try:
            await StreamingSession(websocket, service_settings, worker, voices).run()
        finally:
            await connections.release()

    # The SPA is mounted last so the established REST and WebSocket routes
    # retain precedence. Client navigation uses local state, so html=True is
    # sufficient without a catch-all that could hide API 404 responses.
    web_console_dist = Path(service_settings.web_console_dist).expanduser().resolve()
    if (
        service_settings.web_console_enabled
        and (web_console_dist / "index.html").is_file()
    ):
        app.mount(
            "/",
            StaticFiles(directory=web_console_dist, html=True, follow_symlink=False),
            name="web-console",
        )

    return app
