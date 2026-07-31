from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from .audio import HEADER_SIZE, iter_audio_frames, to_pcm16
from .config import Settings
from .errors import BackendError, StaleInferenceError
from .worker import SerializedInferenceWorker, VoiceRegistry


class ProtocolViolation(ValueError):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _object(payload: str, maximum_bytes: int) -> dict[str, Any]:
    if len(payload.encode("utf-8")) > maximum_bytes:
        raise ProtocolViolation("control_frame_too_large", "Control frame exceeds the configured limit.")
    try:
        value = json.loads(payload)
    except json.JSONDecodeError:
        raise ProtocolViolation("invalid_json", "Control frame is not valid JSON.") from None
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        raise ProtocolViolation("invalid_message", "Control frame must be an object with a string type.")
    return value


def _uint_string(value: Any, field_name: str, bits: int) -> int:
    if not isinstance(value, str) or not value or not value.isascii() or not value.isdecimal():
        raise ProtocolViolation("invalid_field", f"{field_name} must be a base-10 string.")
    if len(value) > 1 and value[0] == "0":
        raise ProtocolViolation("invalid_field", f"{field_name} must use canonical base-10 form.")
    number = int(value)
    if number >= 1 << bits:
        raise ProtocolViolation("invalid_field", f"{field_name} exceeds uint{bits}.")
    return number


def _string(value: Any, field_name: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ProtocolViolation("invalid_field", f"{field_name} must be a non-empty string.")
    return value


def _id(number: int) -> str:
    return str(number)


@dataclass(slots=True)
class SegmentJob:
    generation_id: int
    token: int
    segment_id: int
    text: str
    text_bytes: int
    language: str
    voice_prompt: Any
    accepted_at: float


@dataclass(slots=True)
class TurnState:
    generation_id: int
    token: int
    input_mode: str
    language: str
    voice_id: str
    voice_prompt: Any
    next_segment_id: int = 0
    next_text_sequence: int = 0
    buffered_text: str = ""
    outstanding: int = 0
    pending_text_bytes: int = 0
    emitted_pcm_bytes: int = 0
    finishing: bool = False
    terminal: str | None = None
    accepted: dict[int, int] = field(default_factory=dict)


class StreamingSession:
    def __init__(
        self,
        websocket: WebSocket,
        settings: Settings,
        worker: SerializedInferenceWorker,
        voices: VoiceRegistry,
    ) -> None:
        self.websocket = websocket
        self.settings = settings
        self.worker = worker
        self.voices = voices
        self.hello_received = False
        self.last_generation_id: int | None = None
        self.turn: TurnState | None = None
        self._token = 0
        self._queue: asyncio.Queue[SegmentJob] = asyncio.Queue(
            maxsize=settings.max_pending_segments
        )
        self._processor: asyncio.Task[None] | None = None
        self._resume_task: asyncio.Task[None] | None = None
        self._send_lock = asyncio.Lock()
        self._closed = False

    async def run(self) -> None:
        await self.websocket.accept()
        self._processor = asyncio.create_task(self._process_segments())
        try:
            await self._receive_loop()
        finally:
            self._closed = True
            self._token += 1
            if self.turn and self.turn.terminal is None:
                self.turn.terminal = "disconnected"
            if self._resume_task:
                self._resume_task.cancel()
            self._purge_local_queue()
            if self._processor:
                self._processor.cancel()
                await asyncio.gather(self._processor, return_exceptions=True)

    async def _receive_loop(self) -> None:
        try:
            while True:
                incoming = await self.websocket.receive()
                if incoming.get("type") == "websocket.disconnect":
                    break
                if incoming.get("bytes") is not None:
                    await self.error("unexpected_binary", "Client messages must be JSON text frames.")
                    continue
                payload = incoming.get("text")
                if payload is None:
                    continue
                try:
                    await self.handle(_object(payload, self.settings.max_control_frame_utf8_bytes))
                except ProtocolViolation as exc:
                    generation_id = None
                    if isinstance(payload, str):
                        try:
                            decoded = json.loads(payload)
                            if isinstance(decoded, dict) and decoded.get("type") == "turn.start":
                                generation_id = _uint_string(decoded.get("generation_id"), "generation_id", 64)
                        except (ValueError, TypeError, json.JSONDecodeError, ProtocolViolation):
                            pass
                    await self.error(
                        exc.code,
                        str(exc),
                        retryable=exc.retryable,
                        generation_id=generation_id,
                    )
        except (WebSocketDisconnect, TimeoutError, RuntimeError):
            pass

    async def _timed_send(self, awaitable: Any) -> None:
        try:
            await asyncio.wait_for(awaitable, timeout=self.settings.send_timeout_seconds)
        except (TimeoutError, RuntimeError):
            self._closed = True
            raise WebSocketDisconnect(code=1011) from None

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self._closed:
            raise WebSocketDisconnect(code=1001)
        async with self._send_lock:
            await self._timed_send(self.websocket.send_json(payload))

    async def send_bytes(self, payload: bytes) -> None:
        if self._closed:
            raise WebSocketDisconnect(code=1001)
        async with self._send_lock:
            await self._timed_send(self.websocket.send_bytes(payload))

    async def error(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        generation_id: int | None = None,
        segment_id: int | None = None,
    ) -> None:
        event: dict[str, Any] = {
            "type": "error",
            "code": code,
            "message": message,
            "retryable": retryable,
        }
        if generation_id is not None:
            event["generation_id"] = _id(generation_id)
        if segment_id is not None:
            event["segment_id"] = _id(segment_id)
        await self.send_json(event)

    async def handle(self, message: dict[str, Any]) -> None:
        message_type = message["type"]
        if not self.hello_received:
            if message_type != "hello":
                raise ProtocolViolation("hello_required", "hello must be the first message.")
            await self._hello(message)
            return
        if message_type == "hello":
            raise ProtocolViolation("duplicate_hello", "hello was already accepted.")
        if message_type == "ping":
            await self.send_json({"type": "pong", "nonce": message.get("nonce")})
            return
        handlers = {
            "turn.start": self._turn_start,
            "segment.commit": self._segment_commit,
            "text.append": self._text_append,
            "text.commit": self._text_commit,
            "turn.finish": self._turn_finish,
            "turn.cancel": self._turn_cancel,
        }
        handler = handlers.get(message_type)
        if handler is None:
            raise ProtocolViolation("unknown_message", "Unsupported control message type.")
        await handler(message)

    async def _hello(self, message: dict[str, Any]) -> None:
        version = message.get("protocol_version")
        if isinstance(version, bool) or version != 1:
            raise ProtocolViolation("unsupported_version", "Only protocol version 1 is supported.")
        _string(message.get("client_id"), "client_id")
        self.hello_received = True
        await self.send_json(
            {
                "type": "session.ready",
                "protocol_version": 1,
                "audio": {
                    "format": "pcm_s16le",
                    "sample_rate": 24000,
                    "channels": 1,
                    "bits_per_sample": 16,
                },
                "limits": {
                    "max_segment_utf8_bytes": self.settings.max_segment_utf8_bytes,
                    "max_segment_codepoints": self.settings.max_segment_codepoints,
                    "max_pending_segments": self.settings.max_pending_segments,
                    "max_pending_text_utf8_bytes": self.settings.max_pending_text_utf8_bytes,
                    "max_audio_payload_bytes": self.settings.max_pcm_payload_bytes,
                },
            }
        )

    async def _turn_start(self, message: dict[str, Any]) -> None:
        generation_id = _uint_string(message.get("generation_id"), "generation_id", 64)
        voice_id = _string(message.get("voice_id"), "voice_id")
        language = _string(message.get("language"), "language")
        input_mode = message.get("input_mode")
        if input_mode not in ("segments", "delta"):
            raise ProtocolViolation("invalid_field", "input_mode must be segments or delta.")
        if self.turn and self.turn.terminal is None:
            raise ProtocolViolation("turn_active", "Cancel or complete the active turn first.")
        if self.last_generation_id is not None and generation_id <= self.last_generation_id:
            raise ProtocolViolation("stale_generation", "generation_id must increase monotonically.")
        try:
            # Capture the prompt for the lifetime of this turn. Voice deletion
            # prevents new turns, but must not invalidate work already begun.
            voice_prompt = self.voices.get(voice_id)
        except KeyError:
            raise ProtocolViolation("voice_not_found", "The requested voice is not registered.")
        self._token += 1
        if self._resume_task:
            self._resume_task.cancel()
        self.last_generation_id = generation_id
        self.turn = TurnState(
            generation_id,
            self._token,
            input_mode,
            language,
            voice_id,
            voice_prompt,
        )
        await self.send_json({"type": "turn.started", "generation_id": _id(generation_id)})

    def _active_turn(self, message: dict[str, Any]) -> TurnState:
        generation_id = _uint_string(message.get("generation_id"), "generation_id", 64)
        turn = self.turn
        if turn is None or turn.generation_id != generation_id:
            raise ProtocolViolation("stale_generation", "Message does not match the active generation.")
        if turn.terminal is not None:
            raise ProtocolViolation("turn_closed", "The generation is already terminal.")
        return turn

    async def _segment_commit(self, message: dict[str, Any]) -> None:
        turn = self._active_turn(message)
        if turn.input_mode != "segments":
            raise ProtocolViolation("wrong_input_mode", "segment.commit requires segments mode.")
        segment_id = _uint_string(message.get("segment_id"), "segment_id", 32)
        text = _string(message.get("text"), "text").strip()
        await self._accept(turn, segment_id, text)

    async def _text_append(self, message: dict[str, Any]) -> None:
        turn = self._active_turn(message)
        if turn.input_mode != "delta":
            raise ProtocolViolation("wrong_input_mode", "text.append requires delta mode.")
        if turn.finishing:
            raise ProtocolViolation("turn_finishing", "No input is accepted after turn.finish.")
        sequence = _uint_string(message.get("sequence"), "sequence", 32)
        if sequence != turn.next_text_sequence:
            raise ProtocolViolation("invalid_sequence", "text.append sequence is not monotonic.")
        text = _string(message.get("text"), "text", allow_empty=True)
        candidate = turn.buffered_text + text
        candidate_bytes = len(candidate.encode("utf-8"))
        if (
            len(candidate) > self.settings.max_delta_codepoints
            or candidate_bytes > self.settings.max_delta_utf8_bytes
            or turn.pending_text_bytes + candidate_bytes > self.settings.max_pending_text_utf8_bytes
        ):
            await self._backpressure(turn)
            await self.error(
                "delta_buffer_full",
                "Delta text was not accepted; retry the same sequence after credits reopen.",
                retryable=True,
                generation_id=turn.generation_id,
            )
            return
        turn.buffered_text = candidate
        turn.next_text_sequence += 1

    async def _text_commit(self, message: dict[str, Any]) -> None:
        turn = self._active_turn(message)
        if turn.input_mode != "delta":
            raise ProtocolViolation("wrong_input_mode", "text.commit requires delta mode.")
        segment_id = _uint_string(message.get("segment_id"), "segment_id", 32)
        if await self._accept(turn, segment_id, turn.buffered_text.strip()):
            turn.buffered_text = ""

    async def _accept(self, turn: TurnState, segment_id: int, text: str) -> bool:
        if turn.finishing:
            await self._reject(turn, segment_id, "turn_finishing", "No input is accepted after finish.")
            return False
        if segment_id != turn.next_segment_id:
            await self._reject(turn, segment_id, "invalid_segment_order", "segment_id is not monotonic.")
            return False
        text_bytes = len(text.encode("utf-8"))
        if not text:
            await self._reject(turn, segment_id, "empty_text", "Segment text is empty.")
            return False
        if len(text) > self.settings.max_segment_codepoints or text_bytes > self.settings.max_segment_utf8_bytes:
            await self._reject(turn, segment_id, "segment_too_long", "Segment text exceeds protocol limits.")
            return False
        local_full = (
            turn.outstanding >= self.settings.max_pending_segments
            or turn.pending_text_bytes + text_bytes > self.settings.max_pending_text_utf8_bytes
        )
        if local_full:
            await self._backpressure(turn)
            await self._reject(turn, segment_id, "queue_full", "The bounded synthesis window is full.", True)
            return False
        if not self.worker.try_reserve():
            await self._backpressure(turn)
            await self._reject(turn, segment_id, "queue_full", "The global synthesis window is full.", True)
            self._schedule_capacity_resume(turn)
            return False
        turn.next_segment_id += 1
        turn.outstanding += 1
        turn.pending_text_bytes += text_bytes
        turn.accepted[segment_id] = text_bytes
        job = SegmentJob(
            turn.generation_id,
            turn.token,
            segment_id,
            text,
            text_bytes,
            turn.language,
            turn.voice_prompt,
            time.perf_counter(),
        )
        try:
            self._queue.put_nowait(job)
        except asyncio.QueueFull:
            self.worker.release_reservation()
            raise RuntimeError("Session queue accounting mismatch.") from None
        await self.send_json(
            {
                "type": "segment.accepted",
                "generation_id": _id(turn.generation_id),
                "segment_id": _id(segment_id),
                "pending_segments": turn.outstanding,
                "window_remaining": self.settings.max_pending_segments - turn.outstanding,
            }
        )
        return True

    def _schedule_capacity_resume(self, turn: TurnState) -> None:
        if self._resume_task is not None and not self._resume_task.done():
            return

        async def announce() -> None:
            await self.worker.wait_for_capacity()
            if self._closed or self.turn is not turn or turn.terminal is not None:
                return
            await self.send_json(
                {
                    "type": "backpressure",
                    "generation_id": _id(turn.generation_id),
                    "pending_segments": turn.outstanding,
                    "window_remaining": self.settings.max_pending_segments - turn.outstanding,
                    "retry_after_ms": self.settings.backpressure_retry_after_ms,
                }
            )

        self._resume_task = asyncio.create_task(announce())

    async def _backpressure(self, turn: TurnState) -> None:
        await self.send_json(
            {
                "type": "backpressure",
                "generation_id": _id(turn.generation_id),
                "pending_segments": turn.outstanding,
                "window_remaining": 0,
                "retry_after_ms": self.settings.backpressure_retry_after_ms,
            }
        )

    async def _reject(
        self,
        turn: TurnState,
        segment_id: int,
        code: str,
        message: str,
        retryable: bool = False,
    ) -> None:
        await self.send_json(
            {
                "type": "segment.rejected",
                "generation_id": _id(turn.generation_id),
                "segment_id": _id(segment_id),
                "code": code,
                "message": message,
                "retryable": retryable,
                **(
                    {"retry_after_ms": self.settings.backpressure_retry_after_ms}
                    if retryable
                    else {}
                ),
                "pending_segments": turn.outstanding,
                "window_remaining": (
                    0 if retryable else self.settings.max_pending_segments - turn.outstanding
                ),
            }
        )

    async def _turn_finish(self, message: dict[str, Any]) -> None:
        turn = self._active_turn(message)
        if turn.input_mode == "delta" and turn.buffered_text:
            raise ProtocolViolation("uncommitted_text", "Commit buffered text before turn.finish.")
        turn.finishing = True
        await self._complete_if_drained(turn)

    async def _turn_cancel(self, message: dict[str, Any]) -> None:
        turn = self._active_turn(message)
        turn.terminal = "cancelled"
        self._token += 1
        if self._resume_task:
            self._resume_task.cancel()
        self._drain_jobs_for(turn)
        turn.accepted.clear()
        turn.outstanding = 0
        turn.pending_text_bytes = 0
        await self.send_json({"type": "turn.cancelled", "generation_id": _id(turn.generation_id)})

    def _drain_jobs_for(self, turn: TurnState) -> list[SegmentJob]:
        drained: list[SegmentJob] = []
        retained: list[SegmentJob] = []
        while True:
            try:
                job = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self._queue.task_done()
            if job.generation_id == turn.generation_id and job.token == turn.token:
                self.worker.release_reservation()
                drained.append(job)
            else:
                retained.append(job)
        for job in retained:
            self._queue.put_nowait(job)
        return drained

    def _purge_local_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            self.worker.release_reservation()
            self._queue.task_done()

    def _is_stale(self, job: SegmentJob) -> bool:
        turn = self.turn
        return (
            self._closed
            or turn is None
            or turn.generation_id != job.generation_id
            or turn.token != job.token
            or turn.terminal is not None
        )

    async def _process_segments(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if self._is_stale(job):
                    self.worker.release_reservation()
                    continue
                inference_started_at = time.perf_counter()
                result = await self.worker.synthesize_reserved(
                    job.text,
                    job.language,
                    job.voice_prompt,
                    lambda job=job: self._is_stale(job),
                )
                inference_elapsed_ms = round(
                    (time.perf_counter() - inference_started_at) * 1000, 3
                )
                if self._is_stale(job):
                    continue
                pcm = to_pcm16(result.samples, result.sample_rate, 24000)
                turn = self.turn
                if turn is None:
                    continue
                if not pcm:
                    raise BackendError("Model returned empty audio.")
                if len(pcm) > self.settings.max_segment_pcm_bytes:
                    raise BackendError("Segment audio exceeds the configured output bound.")
                if turn.emitted_pcm_bytes + len(pcm) > self.settings.max_generation_pcm_bytes:
                    raise BackendError("Generation audio exceeds the configured output bound.")
                for frame in iter_audio_frames(
                    pcm,
                    job.generation_id,
                    job.segment_id,
                    chunk_samples=self.settings.pcm_chunk_samples,
                    sample_rate=24000,
                ):
                    if self._is_stale(job):
                        break
                    if len(frame) - HEADER_SIZE > self.settings.max_pcm_payload_bytes:
                        raise BackendError("Audio payload exceeds the advertised receiver cap.")
                    await self.send_bytes(frame)
                if self._is_stale(job):
                    continue
                turn.emitted_pcm_bytes += len(pcm)
                turn.outstanding -= 1
                turn.pending_text_bytes -= job.text_bytes
                turn.accepted.pop(job.segment_id, None)
                await self.send_json(
                    {
                        "type": "segment.completed",
                        "generation_id": _id(job.generation_id),
                        "segment_id": _id(job.segment_id),
                        "elapsed_ms": round(
                            (time.perf_counter() - job.accepted_at) * 1000, 3
                        ),
                        "inference_ms": inference_elapsed_ms,
                        "pending_segments": turn.outstanding,
                        "window_remaining": self.settings.max_pending_segments - turn.outstanding,
                    }
                )
                await self._complete_if_drained(turn)
            except StaleInferenceError:
                pass
            except WebSocketDisconnect:
                self._closed = True
                try:
                    await self.websocket.close(code=1011, reason="Output path closed")
                except Exception:
                    pass
                return
            except BackendError as exc:
                await self._fail_turn(job, exc.code, str(exc))
            except Exception:
                await self._fail_turn(job, "inference_failed", "TTS inference failed.")
            finally:
                self._queue.task_done()

    async def _segment_failed(self, turn: TurnState, segment_id: int, code: str, message: str) -> None:
        await self.send_json(
            {
                "type": "segment.failed",
                "generation_id": _id(turn.generation_id),
                "segment_id": _id(segment_id),
                "code": code,
                "message": message,
                "retryable": False,
                "pending_segments": 0,
                "window_remaining": self.settings.max_pending_segments,
            }
        )

    async def _fail_turn(self, job: SegmentJob, code: str, message: str) -> None:
        turn = self.turn
        if turn is None or turn.generation_id != job.generation_id or turn.terminal is not None:
            return
        turn.terminal = "failed"
        self._token += 1
        if self._resume_task:
            self._resume_task.cancel()
        self._drain_jobs_for(turn)
        for segment_id in sorted(turn.accepted):
            await self._segment_failed(turn, segment_id, code, message)
        turn.accepted.clear()
        turn.outstanding = 0
        turn.pending_text_bytes = 0
        await self.send_json(
            {
                "type": "turn.failed",
                "generation_id": _id(turn.generation_id),
                "code": code,
                "message": message,
            }
        )

    async def _complete_if_drained(self, turn: TurnState) -> None:
        if turn.finishing and turn.outstanding == 0 and turn.terminal is None:
            turn.terminal = "completed"
            if self._resume_task:
                self._resume_task.cancel()
            await self.send_json({"type": "turn.completed", "generation_id": _id(turn.generation_id)})
