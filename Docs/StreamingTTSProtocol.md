# Streaming TTS WebSocket Protocol v1

Status: frozen for the initial Qwen TTS backend and Unreal plugin implementation.

## Transport

- One bidirectional WebSocket connection per Unreal client.
- UTF-8 JSON text frames carry control messages.
- Binary frames carry one fixed-size header followed by signed PCM16 little-endian audio.
- Protocol v1 audio is always 24000 Hz, mono, 16 bits per sample.
- Audio is never base64 encoded.

## Identity And Ordering

- `generation_id` is an unsigned 64-bit integer chosen by the client and incremented for every new spoken turn.
- `segment_id` is an unsigned 32-bit integer, starts at zero for a generation, and increases monotonically.
- `chunk_id` is an unsigned 32-bit integer, starts at zero for a segment, and increases monotonically.
- JSON carries every id as a base-10 string (`"42"`), never as a JSON number. This avoids loss through Unreal's double-backed JSON number representation. Binary headers keep their integer representation.
- A client must discard binary frames whose generation does not equal its active generation.
- A server serializes synthesis per session and emits audio in segment order.
- A connection requires strictly increasing, never reused `generation_id` values. A reconnect creates a new connection identity and may restart numbering.

## Connection State Machine

- `Connected`: WebSocket exists but only `hello` is accepted.
- `Ready`: `hello` succeeded; `turn.start` and `ping` are accepted.
- `Active`: one generation accepts input. A second `turn.start` is rejected with `turn_active`; replacement requires `turn.cancel`, its acknowledgement, then a higher generation id.
- `Finishing`: `turn.finish` was accepted; no more input is accepted, while queued work drains.
- `Ready`: reached again after exactly one `turn.completed`, `turn.failed`, or `turn.cancelled` terminal event.
- Disconnect marks the active generation stale, purges its queued jobs, closes its output path, and releases all per-connection buffers. An uninterruptible active model call may finish internally but must not emit afterward.

## Client JSON Messages

### `hello`

```json
{"type":"hello","protocol_version":1,"client_id":"ue-demo"}
```

### `turn.start`

```json
{"type":"turn.start","generation_id":"42","voice_id":"npc_01","language":"Chinese","input_mode":"segments"}
```

`input_mode` is either `segments` or `delta`. A client must not mix both modes in one generation.

### `segment.commit`

Used by the MultiProviderLLM adapter because `OnTextSegment` already supplies complete readable fragments.

```json
{"type":"segment.commit","generation_id":"42","segment_id":"0","text":"你好，很高兴见到你。"}
```

### `text.append` and `text.commit`

Optional lower-level delta mode. `text.append` adds text to the server-side turn buffer. `text.commit` atomically moves the buffered text into the specified segment.

```json
{"type":"text.append","generation_id":"42","sequence":"0","text":"你好，"}
```

```json
{"type":"text.commit","generation_id":"42","segment_id":"0"}
```

### `turn.finish`

Signals that no more segments will arrive. `turn.completed` is emitted only after every accepted segment has finished.

```json
{"type":"turn.finish","generation_id":"42"}
```

### `turn.cancel`

Cancellation removes queued work and invalidates active results. A model call that cannot be preempted may finish internally, but its result must not be emitted.

```json
{"type":"turn.cancel","generation_id":"42"}
```

### `ping`

```json
{"type":"ping","nonce":"optional-client-value"}
```

## Server JSON Events

- `session.ready`: `{"type":"session.ready","protocol_version":1,"audio":{"format":"pcm_s16le","sample_rate":24000,"channels":1,"bits_per_sample":16},"limits":{"max_segment_utf8_bytes":2048,"max_segment_codepoints":512,"max_pending_segments":8,"max_pending_text_utf8_bytes":8192,"max_audio_payload_bytes":1048576}}`.
- `turn.started`: `{"type":"turn.started","generation_id":"42"}`.
- `segment.accepted`: `{"type":"segment.accepted","generation_id":"42","segment_id":"0","pending_segments":1,"window_remaining":7}`. This is the ownership boundary: Unreal retains the text until this event arrives; after it arrives the server owns delivery or a terminal failure.
- `segment.rejected`: `{"type":"segment.rejected","generation_id":"42","segment_id":"0","code":"queue_full","message":"...","retryable":true,"retry_after_ms":100,"pending_segments":8,"window_remaining":0}`. A retryable rejection does not consume the id; the client retains and retries the same id after the advertised delay or after the window reopens, whichever happens first.
- `segment.completed`: `{"type":"segment.completed","generation_id":"42","segment_id":"0","elapsed_ms":1240.5,"inference_ms":1188.2,"pending_segments":0,"window_remaining":8}` after every binary chunk for the segment has been emitted. `elapsed_ms` measures acceptance-to-return wall time (including queueing); `inference_ms` measures the serialized model call. Both are additive diagnostic fields that older clients may ignore.
- `segment.failed`: `{"type":"segment.failed","generation_id":"42","segment_id":"0","code":"inference_failed","message":"...","retryable":false}`. Synthesis failure is terminal for the turn and is followed by exactly one `turn.failed`.
- `turn.completed`: input was finished and all accepted segments completed.
- `turn.cancelled`: `{"type":"turn.cancelled","generation_id":"42"}`. It is acknowledged immediately after stale marking and queue purge, even if an uninterruptible model call is still unwinding.
- `turn.failed`: `{"type":"turn.failed","generation_id":"42","code":"inference_failed","message":"..."}`.
- `backpressure`: `{"type":"backpressure","generation_id":"42","pending_segments":8,"window_remaining":0,"retry_after_ms":100}`. The client pauses submission. A positive `window_remaining` is an immediate resume signal; otherwise the client retries only its oldest unaccepted segment after `retry_after_ms`. This timer path is required when global GPU capacity is consumed entirely by another connection, because the blocked client has no local completion event to reopen its window.
- `error`: structured error containing `code`, `message`, optional string ids, and `retryable`.
- `pong`: ping response carrying the original nonce.

Exactly one terminal event is emitted for each accepted segment (`segment.completed` or `segment.failed`) unless an aggregate `turn.cancelled` releases ownership for every still-outstanding segment. Exactly one terminal event is emitted for each started turn (`turn.completed`, `turn.failed`, or `turn.cancelled`). `turn.finish` must be delayed client-side until every local segment has received `segment.accepted`; finishing during backpressure must never drop retained text.

The server must not include reference-audio contents, private transcripts, model paths containing credentials, or stack traces in production errors.

## Binary Audio Frame

All integer fields are little-endian. The header is exactly 36 bytes and is packed as `<4sHHQIIIHHI`.

| Offset | Size | Type | Field |
| --- | ---: | --- | --- |
| 0 | 4 | bytes | Magic ASCII `TTS1` |
| 4 | 2 | uint16 | Protocol version, always `1` |
| 6 | 2 | uint16 | Flags: `1=begin`, `2=end` |
| 8 | 8 | uint64 | `generation_id` |
| 16 | 4 | uint32 | `segment_id` |
| 20 | 4 | uint32 | `chunk_id` |
| 24 | 4 | uint32 | Sample rate, `24000` |
| 28 | 2 | uint16 | Channels, `1` |
| 30 | 2 | uint16 | Bits per sample, `16` |
| 32 | 4 | uint32 | PCM payload bytes |
| 36 | N | bytes | PCM16 little-endian payload |

Receivers must reject wrong magic/version/format, truncated headers, payload-length mismatch, non-monotonic chunks, and unreasonable payload sizes.

- One protocol audio frame corresponds to one logical WebSocket binary message.
- Unreal must bind `IWebSocket::OnBinaryMessage`, copy each callback payload immediately, and reassemble until `bIsLastFragment=true`; the 36-byte parser runs only after reassembly. Do not bind `OnRawMessage` for this protocol because UE also broadcasts text traffic through that delegate and its `BytesRemaining` value is only fragment-local.
- Fields are decoded bytewise. C++ must not reinterpret a packed struct over untrusted network bytes.
- Reject unknown flag bits, `begin` on a nonzero chunk, chunks after `end`, odd PCM payload length, header-plus-payload arithmetic overflow, and payloads beyond the advertised receiver cap.

## Limits And Backpressure Defaults

- Maximum submitted segment text after Unicode-preserving trim: 512 Unicode code points and 2048 UTF-8 bytes; both limits apply.
- Maximum buffered delta text: 2048 Unicode code points and 8192 UTF-8 bytes; both limits apply.
- Maximum pending segments per session: 8.
- Maximum pending text per session: 8192 UTF-8 bytes.
- Default PCM chunk size: 4096 samples (8192 bytes).
- Empty/whitespace segments are rejected.

Pending counts include the currently synthesizing segment. Production configuration must additionally bound total connections, the global GPU queue, per-segment output duration/bytes, and WebSocket send time. Model access is globally serialized per GPU, not merely per connection. Worker exceptions fail the affected turn but must not kill the worker loop. The model adapter must verify a 24000 Hz result or explicitly resample before framing.

Limits are configurable on the server but its advertised/implemented values must never exceed receiver safety bounds without a future protocol version.

## MultiProviderLLM Mapping

- The integration starts `turn.start` lazily on the first `OnTextSegment`, because the current LLM component has no reliable turn-start event during interrupt-and-replace. An empty LLM response creates no TTS turn.
- `OnTextSegment`: `segment.commit`; a TTS-side aggregator may merge fragments shorter than its minimum readable length.
- `OnTurnCompleted`: flush aggregator, then `turn.finish`.
- `OnTurnInterrupted`: `turn.cancel`, increment local generation, replace/reset procedural audio, and ignore late old-generation frames.
- `OnConversationError`: cancel only while that LLM/TTS input generation is still open; unrelated idle/local-validation errors must not stop audio that is already draining.
- `OnReasoningDelta`: never submitted to TTS.

## Completion And Playback Semantics

- `segment.completed` means transport emission finished, not that Unreal finished playing it.
- `turn.completed` means the server has emitted all audio, not that the Unreal audio queue drained.
- Unreal emits its own speech-completed event only after `turn.completed` was received and the procedural-audio queue reached zero.
