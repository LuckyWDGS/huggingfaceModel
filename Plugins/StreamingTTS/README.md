# StreamingTTS for Unreal Engine 5.8

This plugin receives versioned TTS audio over WebSocket, plays 24 kHz mono PCM16 through `USoundWaveProcedural`, and optionally bridges streamed text from `MultiProviderLLM` into spoken segments.

## Modules

- `StreamingTTS`: independent runtime transport, protocol validation, ordering, cancellation, buffering, and procedural playback.
- `StreamingTTSLLMBridge`: narrow runtime adapter from `ULLMConversationComponent` to `UStreamingTTSComponent`. It never forwards `OnReasoningDelta`.

The model and CUDA runtime stay in the external Python service; Unreal only sends text and receives PCM.

## Blueprint setup

Add these components to the digital-human Actor or Pawn:

1. `LLM 对话组件` (`ULLMConversationComponent`).
2. `流式 TTS 组件` (`UStreamingTTSComponent`).
3. `LLM 到 TTS 语音协调组件` (`ULLMTTSSpeechCoordinatorComponent`).

Configure the TTS component:

- `TTS WebSocket 地址`: normally `ws://127.0.0.1:8765/v1/tts/stream`.
- `客户端 ID`: a stable diagnostic name such as `ue-demo`.
- `断线自动重连`: enabled for local development by default.

Configure the coordinator:

- Assign the LLM and TTS components, or leave both empty when all three components share one Actor; they are discovered during `BeginPlay`.
- Set `声音 ID` to a voice registered by the backend, for example `npc_01`.
- Keep `语言` as `Chinese` for Chinese dialogue.
- `最短可读字符数`, `单段最多字符数`, and `短句最长等待秒数` control aggregation. The default maximum wait is 0.6 seconds.

In the Actor's `BeginPlay` Blueprint graph, call `连接 TTS 服务`. Wait for `连接状态改变 = 已就绪` before sending the first LLM user message. The coordinator then works automatically:

- LLM `OnTextSegment` -> aggregated `segment.commit`.
- LLM normal completion -> flush remaining text, then `turn.finish`.
- LLM interruption/error while its TTS input is open -> `turn.cancel` and a fresh local audio generation.
- LLM reasoning output -> ignored and never spoken.

## Direct TTS Blueprint flow

The LLM bridge is optional. For direct TTS:

1. Call `开始 TTS 语音轮次` with the voice and language.
2. Call `提交 TTS 文本段` for complete readable fragments.
3. Call `结束 TTS 文本输入` after the final fragment.
4. Handle `语音开始播放`, `服务端已接受文本段`, `TTS 错误`, and `本地语音队列已消费` as needed.

`本地语音队列已消费` means the server emitted the complete turn and Unreal's procedural queue reached zero. It is a logical queue-drain signal, not a sample-accurate guarantee that the physical speaker has finished.

## Cancellation and replacement

Call `取消当前 TTS 语音` when the player interrupts the avatar. Cancellation:

- retains no unsent text from the old turn;
- ignores all late binary frames whose generation ID is stale;
- waits for the server cancellation acknowledgement before starting a replacement generation on the same connection;
- stops the old audio component and swaps in a new `USoundWaveProcedural`, avoiding the audio-thread race caused by reusing `ResetAudio()`.

The client retains each submitted text segment until `segment.accepted`. Retryable backpressure resends the same segment ID without losing text, and `turn.finish` is delayed until every local segment crosses that ownership boundary.

## Audio and protocol contract

- WebSocket text frames: UTF-8 JSON controls with decimal-string IDs.
- WebSocket binary messages: exact 36-byte little-endian `TTS1` header followed by PCM16.
- Audio: signed PCM16 little-endian, 24000 Hz, mono.
- Receiver cap: 1 MiB PCM payload per logical binary message.

The client rejects wrong magic/version/format, malformed sizes, odd PCM payloads, invalid flags, fragmented-message overflow, stale generations, and non-monotonic segment/chunk order.

## Verification commands

Build the editor target and run the plugin tests from a developer shell:

```powershell
$env:UE_ROOT="C:\Program Files\Epic Games\UE_5.8"
$env:PROJECT_FILE="D:\Projects\MyGame\MyGame.uproject"
& "$env:UE_ROOT\Engine\Build\BatchFiles\Build.bat" MyGameEditor Win64 Development -Project="$env:PROJECT_FILE" -WaitMutex -NoHotReloadFromIDE

& "$env:UE_ROOT\Engine\Binaries\Win64\UnrealEditor-Cmd.exe" "$env:PROJECT_FILE" -ExecCmds="Automation RunTests StreamingTTS" -unattended -nop4 -nosplash -NullRHI -ddc=noshared -TestExit="Automation Test Queue Empty"
```
