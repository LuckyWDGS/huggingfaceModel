<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CircleStop, Copy, Link, Pause, Play, RadioTower, Send, Trash2, Unplug } from '@lucide/vue'
import { websocketUrl } from '@/api/client'
import type { VoiceInfo } from '@/api/types'
import {
  MAX_AUDIO_PAYLOAD_BYTES,
  MAX_SEGMENT_CODEPOINTS,
  MAX_SEGMENT_UTF8_BYTES,
  acceptAudioFrame,
  clampRetryAfter,
  isAudioSequenceComplete,
  negotiateSessionReady,
  parseAudioFrame,
  parseCanonicalUintString,
  splitSegments,
  type AudioSequenceState,
} from './protocol'
import { PcmPlayer } from '@/audio/pcmPlayer'
import { formatDurationMs } from '@/utils/duration'

type StreamPhase = 'idle' | 'starting' | 'active' | 'cancelling' | 'finishing'
interface TimelineEvent { id: number; time: string; type: string; generation?: string; segment?: string; detail: string; status: 'ok' | 'warn' | 'error' | 'idle' }

const props = defineProps<{ voices: readonly VoiceInfo[] }>()
const url = ref(websocketUrl())
const voiceId = ref('')
const text = ref('你好，欢迎使用 Qwen TTS 流式调试。\n这里会逐段发送文本，并实时播放服务端返回的语音。')
const connected = ref(false)
const ready = ref(false)
const activeGeneration = ref('')
const phase = ref<StreamPhase>('idle')
const paused = ref(false)
const bytesReceived = ref(0)
const bufferSeconds = ref(0)
const turnElapsedMs = ref<number | null>(null)
const error = ref('')
const events = ref<TimelineEvent[]>([])
const selectedEvent = ref<TimelineEvent | null>(null)
const player = new PcmPlayer()

let ws: WebSocket | null = null
let connectionEpoch = 0
let eventId = 0
let generationCounter = BigInt(Date.now())
let pendingSegments: string[] = []
let nextSegment = 0
let sendTimer: number | null = null
let awaitingAccepted = false
let finishSent = false
let cancellingGeneration = ''
let audioSequence: AudioSequenceState | null = null
let audioEpoch = 0
let audioWork: Promise<void> = Promise.resolve()
let maxSegmentCodepoints = MAX_SEGMENT_CODEPOINTS
let maxSegmentUtf8Bytes = MAX_SEGMENT_UTF8_BYTES
let maxAudioPayloadBytes = MAX_AUDIO_PAYLOAD_BYTES
let maxPendingSegments = 8
let turnStartedAt: number | null = null
let turnTimer: number | null = null

watch(() => props.voices, (items) => { if (!items.some((item) => item.voice_id === voiceId.value)) voiceId.value = items[0]?.voice_id || '' }, { immediate: true })
const streaming = computed(() => phase.value !== 'idle')
const canStart = computed(() => Boolean(ready.value && voiceId.value && text.value.trim() && phase.value === 'idle'))
const segmentCount = computed(() => splitSegments(text.value, maxSegmentCodepoints, maxSegmentUtf8Bytes).length)

function redactUrl(value: string): string {
  try {
    const parsed = new URL(value, window.location.href)
    parsed.username = ''
    parsed.password = ''
    parsed.search = ''
    return parsed.toString()
  } catch {
    return '[无效或已隐藏的 URL]'
  }
}

function sanitizeDetail(value: unknown, key = ''): unknown {
  if (key === 'text' && typeof value === 'string') return `[文本已隐藏，共 ${Array.from(value).length} 个字符]`
  if (key === 'url' && typeof value === 'string') return redactUrl(value)
  if (Array.isArray(value)) return value.map((item) => sanitizeDetail(item))
  if (value !== null && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value as Record<string, unknown>).map(([childKey, child]) => [childKey, sanitizeDetail(child, childKey)]))
  }
  return value
}

function log(type: string, detail: unknown, status: TimelineEvent['status'] = 'ok', segment?: string): void {
  events.value.unshift({
    id: ++eventId,
    time: new Date().toLocaleTimeString('zh-CN', { hour12: false }) + '.' + String(Date.now() % 1000).padStart(3, '0'),
    type,
    generation: activeGeneration.value || undefined,
    segment,
    detail: JSON.stringify(sanitizeDetail(detail), null, 2),
    status,
  })
  if (events.value.length > 200) events.value.length = 200
}

function sendOn(socket: WebSocket, message: Record<string, unknown>): void {
  if (socket.readyState !== WebSocket.OPEN) throw new Error('WebSocket 尚未连接')
  socket.send(JSON.stringify(message))
  log(`发送 ${String(message.type)}`, message)
}

function send(message: Record<string, unknown>): void {
  if (!ws) throw new Error('WebSocket 尚未连接')
  sendOn(ws, message)
}

function stopTimer(): void {
  if (sendTimer !== null) window.clearTimeout(sendTimer)
  sendTimer = null
}

function startTurnTimer(): void {
  if (turnTimer !== null) window.clearInterval(turnTimer)
  turnStartedAt = performance.now()
  turnElapsedMs.value = 0
  turnTimer = window.setInterval(() => {
    if (turnStartedAt !== null) turnElapsedMs.value = performance.now() - turnStartedAt
  }, 100)
}

function stopTurnTimer(): void {
  if (turnTimer !== null) window.clearInterval(turnTimer)
  turnTimer = null
  if (turnStartedAt !== null) turnElapsedMs.value = performance.now() - turnStartedAt
  turnStartedAt = null
}

function invalidateAudio(stopPlayback: boolean): void {
  audioEpoch += 1
  audioSequence = null
  if (stopPlayback) {
    player.stop()
    bufferSeconds.value = 0
  }
}

function resetTurn(stopPlayback: boolean): void {
  stopTimer()
  stopTurnTimer()
  awaitingAccepted = false
  finishSent = false
  cancellingGeneration = ''
  phase.value = 'idle'
  invalidateAudio(stopPlayback)
}

function closeForProtocol(socket: WebSocket, message: string): void {
  error.value = message
  log('protocol.error', { message }, 'error')
  if (ws === socket) ws = null
  connected.value = false
  ready.value = false
  resetTurn(true)
  socket.close(1002, 'protocol error')
}

function generationOf(event: Record<string, unknown>): string | null {
  const parsed = parseCanonicalUintString(event.generation_id, 64)
  return parsed === null ? null : parsed.toString()
}

function segmentOf(event: Record<string, unknown>): number | null {
  const parsed = parseCanonicalUintString(event.segment_id, 32)
  return parsed === null || parsed > BigInt(Number.MAX_SAFE_INTEGER) ? null : Number(parsed)
}

function scheduleAudio(frame: ReturnType<typeof parseAudioFrame>): void {
  const epoch = audioEpoch
  audioWork = audioWork.then(async () => {
    if (epoch !== audioEpoch) return
    await player.enqueue(frame.pcm, frame.sampleRate)
    if (epoch !== audioEpoch) {
      player.stop()
      return
    }
    bufferSeconds.value = player.queuedSeconds
  }).catch((cause: unknown) => {
    error.value = cause instanceof Error ? cause.message : 'PCM 播放失败'
    log('audio.playback.error', { message: error.value }, 'error')
  })
}

function handleBinary(socket: WebSocket, data: ArrayBuffer): void {
  if (ws !== socket || !audioSequence || phase.value === 'cancelling' || phase.value === 'idle') return
  try {
    const frame = parseAudioFrame(data, maxAudioPayloadBytes)
    acceptAudioFrame(frame, audioSequence)
    bytesReceived.value += frame.pcm.byteLength
    scheduleAudio(frame)
    log('audio.chunk', { flags: frame.flags, chunk_id: frame.chunkId, bytes: frame.pcm.byteLength }, 'ok', String(frame.segmentId))
  } catch (cause) {
    closeForProtocol(socket, cause instanceof Error ? cause.message : '音频帧解析失败')
  }
}

function finishTerminal(type: string, event: Record<string, unknown>, generation: string, socket: WebSocket): void {
  const matchesCancelling = phase.value === 'cancelling' && generation === cancellingGeneration
  const matchesActive = phase.value !== 'cancelling' && generation === activeGeneration.value
  if (!matchesCancelling && !matchesActive) return
  if (type === 'turn.completed' && !matchesCancelling && !isAudioSequenceComplete(audioSequence, pendingSegments.length)) {
    closeForProtocol(socket, 'turn.completed 到达时音频分段尚未完整 end')
    return
  }
  if (type === 'turn.failed') error.value = String(event.message || 'TTS 轮次失败')
  stopTimer()
  stopTurnTimer()
  awaitingAccepted = false
  finishSent = false
  cancellingGeneration = ''
  if (type === 'turn.completed') audioSequence = null
  else invalidateAudio(true)
  phase.value = 'idle'
}

function handleControl(socket: WebSocket, event: Record<string, unknown>): void {
  const type = typeof event.type === 'string' ? event.type : 'unknown'
  log(type, event, type.includes('error') || type.includes('failed') ? 'error' : type.includes('reject') || type === 'backpressure' ? 'warn' : 'ok', event.segment_id === undefined ? undefined : String(event.segment_id))

  if (type === 'session.ready') {
    const limits = negotiateSessionReady(event)
    if (!limits) {
      closeForProtocol(socket, 'session.ready 的协议、音频格式或安全上限不兼容')
      return
    }
    maxSegmentCodepoints = limits.maxSegmentCodepoints
    maxSegmentUtf8Bytes = limits.maxSegmentUtf8Bytes
    maxAudioPayloadBytes = limits.maxAudioPayloadBytes
    maxPendingSegments = limits.maxPendingSegments
    ready.value = true
    return
  }
  if (type === 'pong') return

  if (type === 'error') {
    let scopedGeneration: string | null = null
    if (event.generation_id !== undefined) {
      scopedGeneration = generationOf(event)
      if (scopedGeneration === null) {
        closeForProtocol(socket, '服务端 error 包含无效 generation_id')
        return
      }
      const expected = phase.value === 'cancelling' ? cancellingGeneration : activeGeneration.value
      if (scopedGeneration !== expected) return
    }
    error.value = String(event.message || 'TTS 服务拒绝了请求')
    if (phase.value === 'starting' || phase.value === 'cancelling') resetTurn(true)
    return
  }

  const generation = generationOf(event)
  if (generation === null) {
    closeForProtocol(socket, `${type} 缺少 canonical string generation_id`)
    return
  }

  if (type === 'turn.started') {
    if (phase.value !== 'starting' || generation !== activeGeneration.value) return
    phase.value = 'active'
    scheduleCurrent(0)
    return
  }

  if (type === 'segment.accepted') {
    if (phase.value !== 'active' || generation !== activeGeneration.value) return
    const segment = segmentOf(event)
    if (segment === null) {
      closeForProtocol(socket, 'segment.accepted 包含无效 segment_id')
      return
    }
    if (!awaitingAccepted || segment !== nextSegment) return
    awaitingAccepted = false
    nextSegment += 1
    scheduleCurrent(300)
    return
  }

  if (type === 'segment.rejected') {
    if (phase.value !== 'active' || generation !== activeGeneration.value) return
    const segment = segmentOf(event)
    if (segment === null) {
      closeForProtocol(socket, 'segment.rejected 包含无效 segment_id')
      return
    }
    if (segment !== nextSegment) return
    awaitingAccepted = false
    if (event.retryable === true) scheduleCurrent(clampRetryAfter(event.retry_after_ms))
    else {
      error.value = String(event.message || '分段被服务端拒绝')
      cancel()
    }
    return
  }

  if (type === 'backpressure') {
    if (phase.value !== 'active' || generation !== activeGeneration.value) return
    if (typeof event.window_remaining !== 'number' || !Number.isSafeInteger(event.window_remaining)
      || event.window_remaining < 0 || event.window_remaining > maxPendingSegments) {
      closeForProtocol(socket, 'backpressure 包含无效 window_remaining')
      return
    }
    const windowRemaining = event.window_remaining
    awaitingAccepted = false
    scheduleCurrent(windowRemaining > 0 ? 0 : clampRetryAfter(event.retry_after_ms))
    return
  }

  if (type === 'segment.failed') {
    if (generation === activeGeneration.value) error.value = String(event.message || 'TTS 分段合成失败')
    return
  }

  if (type === 'turn.completed' || type === 'turn.cancelled' || type === 'turn.failed') {
    finishTerminal(type, event, generation, socket)
  }
}

async function connect(): Promise<void> {
  disconnect()
  const attempt = ++connectionEpoch
  error.value = ''
  try { await player.unlock() } catch { /* browser may defer until audio arrives */ }
  if (attempt !== connectionEpoch) return
  const socket = new WebSocket(url.value)
  ws = socket
  socket.binaryType = 'arraybuffer'
  socket.onopen = () => {
    if (ws !== socket) return
    connected.value = true
    log('websocket.connected', { url: url.value })
    sendOn(socket, { type: 'hello', protocol_version: 1, client_id: 'qwen-web-console' })
  }
  socket.onmessage = (message) => {
    if (ws !== socket) return
    if (message.data instanceof ArrayBuffer) {
      handleBinary(socket, message.data)
      return
    }
    let event: Record<string, unknown>
    try { event = JSON.parse(String(message.data)) as Record<string, unknown> } catch {
      closeForProtocol(socket, '收到无效 JSON 控制消息')
      return
    }
    handleControl(socket, event)
  }
  socket.onerror = () => {
    if (ws !== socket) return
    error.value = 'WebSocket 连接失败'
    log('websocket.error', { message: error.value }, 'error')
  }
  socket.onclose = (event) => {
    if (ws !== socket) return
    ws = null
    connected.value = false
    ready.value = false
    resetTurn(true)
    log('websocket.closed', { code: event.code, reason: event.reason }, event.wasClean ? 'idle' : 'error')
  }
}

function disconnect(): void {
  connectionEpoch += 1
  const socket = ws
  if (socket?.readyState === WebSocket.OPEN && phase.value !== 'idle') {
    try { sendOn(socket, { type: 'turn.cancel', generation_id: activeGeneration.value }) } catch { /* closing */ }
  }
  ws = null
  socket?.close(1000, 'console disconnect')
  connected.value = false
  ready.value = false
  resetTurn(true)
}

function start(): void {
  if (!canStart.value) return
  pendingSegments = splitSegments(text.value, maxSegmentCodepoints, maxSegmentUtf8Bytes)
  if (!pendingSegments.length) return
  nextSegment = 0
  awaitingAccepted = false
  finishSent = false
  generationCounter += 1n
  activeGeneration.value = generationCounter.toString()
  bytesReceived.value = 0
  bufferSeconds.value = 0
  paused.value = false
  phase.value = 'starting'
  startTurnTimer()
  audioSequence = { generationId: generationCounter, nextSegmentId: 0, activeSegmentId: null, nextChunkId: 0, completedSegments: new Set() }
  send({ type: 'turn.start', generation_id: activeGeneration.value, voice_id: voiceId.value, language: 'Chinese', input_mode: 'segments' })
}

function scheduleCurrent(delay: number): void {
  stopTimer()
  sendTimer = window.setTimeout(() => {
    sendTimer = null
    if (phase.value !== 'active' || paused.value || awaitingAccepted) return
    if (nextSegment >= pendingSegments.length) {
      if (!finishSent) {
        finishSent = true
        phase.value = 'finishing'
        send({ type: 'turn.finish', generation_id: activeGeneration.value })
      }
      return
    }
    awaitingAccepted = true
    send({ type: 'segment.commit', generation_id: activeGeneration.value, segment_id: String(nextSegment), text: pendingSegments[nextSegment] })
  }, Math.max(0, delay))
}

function togglePause(): void {
  paused.value = !paused.value
  if (!paused.value && phase.value === 'active') scheduleCurrent(0)
}

function cancel(): void {
  if (phase.value === 'idle' || phase.value === 'cancelling') return
  const socket = ws
  cancellingGeneration = activeGeneration.value
  phase.value = 'cancelling'
  stopTimer()
  awaitingAccepted = false
  invalidateAudio(true)
  if (socket?.readyState === WebSocket.OPEN) sendOn(socket, { type: 'turn.cancel', generation_id: cancellingGeneration })
  else resetTurn(true)
}

async function copy(value: string): Promise<void> { await navigator.clipboard.writeText(value) }
onBeforeUnmount(() => { disconnect(); stopTurnTimer(); void player.close() })
</script>

<template>
  <div class="stream-page">
    <section class="panel connection-bar">
      <div class="field"><label for="ws-url">WebSocket 地址</label><div class="input-button"><input id="ws-url" v-model="url" class="control" :disabled="connected" /><button class="btn icon-btn" type="button" aria-label="复制地址" @click="copy(url)"><Copy :size="16" /></button></div></div>
      <div class="field"><label for="stream-voice">声音</label><select id="stream-voice" v-model="voiceId" class="control" :disabled="streaming"><option v-for="voice in voices" :key="voice.voice_id" :value="voice.voice_id">{{ voice.display_name || voice.voice_id }}</option></select></div>
      <div class="connect-state"><span :class="['status-dot', { ok: ready }]" />{{ ready ? '协议就绪' : connected ? '正在握手' : '未连接' }}<button v-if="!connected" class="btn btn-primary" type="button" @click="connect"><Link :size="16" />连接</button><button v-else class="btn" type="button" @click="disconnect"><Unplug :size="16" />断开</button></div>
    </section>
    <p v-if="error" class="error-banner" role="alert">{{ error }}</p>
    <div class="stream-grid">
      <section class="panel editor"><header><h2 class="panel-title"><Send :size="18" />增量文本编辑器</h2></header><textarea v-model="text" class="control" maxlength="8192" aria-label="流式文本" /><div class="editor-footer"><span>{{ segmentCount }} 段 / {{ text.length }} 字符</span><div><button class="btn" type="button" :disabled="phase !== 'active'" @click="togglePause"><Pause v-if="!paused" :size="16" /><Play v-else :size="16" />{{ paused ? '继续发送' : '暂停发送' }}</button><button v-if="!streaming" class="btn btn-primary" type="button" :disabled="!canStart" @click="start"><Send :size="16" />开始发送</button><button v-else class="btn btn-danger" type="button" :disabled="phase === 'cancelling'" @click="cancel"><CircleStop :size="16" />{{ phase === 'cancelling' ? '等待取消确认' : '取消' }}</button></div></div></section>
      <section class="panel monitor"><header><h2 class="panel-title"><RadioTower :size="18" />实时音频监控</h2></header><div class="monitor-metrics"><div><small>本轮耗时</small><strong>{{ turnElapsedMs === null ? '—' : formatDurationMs(turnElapsedMs) }}</strong></div><div><small>缓冲时长</small><strong>{{ bufferSeconds.toFixed(2) }} s</strong></div><div><small>播放状态</small><strong><i :class="['status-dot', { ok: streaming }]" />{{ streaming ? '播放中' : '空闲' }}</strong></div><div><small>累计接收</small><strong>{{ (bytesReceived / 1024).toFixed(1) }} KB</strong></div></div><div class="waveform" aria-hidden="true"><i v-for="n in 43" :key="n" :style="{ height: `${8 + ((n * 17) % 37)}px` }" /></div><button class="btn" type="button" @click="player.stop(); bufferSeconds = 0"><CircleStop :size="16" />停止本地播放</button></section>
    </div>
    <section class="panel timeline"><header><h2 class="panel-title">协议事件时间线</h2><button class="btn" type="button" @click="events = []; selectedEvent = null"><Trash2 :size="16" />清空</button></header><div class="timeline-body"><div class="event-list"><button v-for="event in events" :key="event.id" type="button" :class="['event-row', event.status, { selected: selectedEvent?.id === event.id }]" @click="selectedEvent = event"><span>{{ event.time }}</span><strong>{{ event.type }}</strong><span>{{ event.generation || '—' }}</span><span>{{ event.segment || '—' }}</span></button><p v-if="!events.length" class="empty">连接服务后，协议事件会在这里显示。</p></div><pre v-if="selectedEvent">{{ selectedEvent.detail }}</pre><div v-else class="event-detail">选择一个事件查看 JSON 详情</div></div></section>
  </div>
</template>

<style scoped>
.stream-page { max-width: 1420px; margin: 0 auto; display: grid; gap: 14px; }.connection-bar { display: grid; grid-template-columns: 1fr .9fr auto; align-items: end; gap: 20px; padding: 16px; }.input-button { display: grid; grid-template-columns: 1fr auto; gap: 8px; }.connect-state { min-width: 260px; display: flex; align-items: center; gap: 9px; padding-left: 20px; border-left: 1px solid var(--border); }.connect-state .btn { margin-left: auto; }.stream-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }.editor > header, .monitor > header, .timeline > header { height: 54px; display: flex; align-items: center; justify-content: space-between; padding: 0 16px; border-bottom: 1px solid var(--border); }.editor textarea { width: calc(100% - 32px); height: 250px; margin: 16px; resize: none; }.editor-footer { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 0 16px 16px; color: var(--muted); }.editor-footer > div { display: flex; gap: 8px; }.monitor { position: relative; padding-bottom: 16px; }.monitor-metrics { display: grid; grid-template-columns: repeat(3, 1fr); padding: 20px 16px; }.monitor-metrics div { display: grid; gap: 9px; padding: 0 16px; border-right: 1px solid var(--border); }.monitor-metrics div:last-child { border: 0; }.monitor-metrics small { color: var(--muted); }.monitor-metrics strong { display: flex; align-items: center; gap: 7px; font-size: 16px; }.waveform { height: 110px; display: flex; justify-content: center; align-items: center; gap: 4px; margin: 0 16px 18px; border-bottom: 1px solid var(--border); }.waveform i { width: 3px; border-radius: 2px; background: #93a4b7; }.monitor > .btn { margin-left: 16px; }.timeline-body { min-height: 270px; display: grid; grid-template-columns: 1.35fr .65fr; }.event-list { max-height: 370px; overflow-y: auto; }.event-row { width: 100%; height: 43px; display: grid; grid-template-columns: 105px 1.2fr 1.4fr 70px; align-items: center; gap: 12px; padding: 0 14px; border: 0; border-bottom: 1px solid var(--border); border-left: 3px solid var(--success); background: white; text-align: left; font-size: 12px; }.event-row:hover, .event-row.selected { background: #f4f8fc; }.event-row.warn { border-left-color: var(--warning); }.event-row.error { border-left-color: var(--danger); }.event-row.idle { border-left-color: #98a2b3; }.event-row span { color: var(--muted); overflow: hidden; text-overflow: ellipsis; }.timeline pre, .event-detail { margin: 0; overflow: auto; padding: 16px; border-left: 1px solid var(--border); background: #fbfcfe; color: #314055; font: 12px/1.6 Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere; }.event-detail { display: grid; place-items: center; color: var(--muted); font-family: inherit; }.timeline .empty { min-height: 250px; }
.monitor-metrics { grid-template-columns: repeat(4, 1fr); }
@media (max-width: 900px) { .connection-bar, .stream-grid { grid-template-columns: 1fr; }.connect-state { min-width: 0; padding: 10px 0 0; border-left: 0; border-top: 1px solid var(--border); }.timeline-body { grid-template-columns: 1fr; }.timeline pre, .event-detail { min-height: 180px; border-left: 0; border-top: 1px solid var(--border); } }
@media (max-width: 600px) { .editor-footer { align-items: stretch; flex-direction: column; }.editor-footer > div { display: grid; grid-template-columns: 1fr 1fr; }.monitor-metrics { padding: 18px 4px; }.monitor-metrics div { padding: 0 10px; }.event-row { grid-template-columns: 90px 1fr 55px; }.event-row span:nth-child(3) { display: none; } }
@media (max-width: 600px) { .monitor-metrics { grid-template-columns: repeat(2, 1fr); row-gap: 20px; }.monitor-metrics div:nth-child(2) { border-right: 0; } }
</style>
