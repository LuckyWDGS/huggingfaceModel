export interface AudioFrame {
  flags: number
  generationId: bigint
  segmentId: number
  chunkId: number
  sampleRate: number
  channels: number
  bitsPerSample: number
  pcm: Int16Array
}

export interface AudioSequenceState {
  generationId: bigint
  nextSegmentId: number
  activeSegmentId: number | null
  nextChunkId: number
  completedSegments: Set<number>
}

export interface NegotiatedLimits {
  maxSegmentCodepoints: number
  maxSegmentUtf8Bytes: number
  maxPendingSegments: number
  maxAudioPayloadBytes: number
}

export const MAX_AUDIO_PAYLOAD_BYTES = 1_048_576
export const MAX_SEGMENT_CODEPOINTS = 512
export const MAX_SEGMENT_UTF8_BYTES = 2_048

const textEncoder = new TextEncoder()

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

function boundedInteger(value: unknown, minimum: number, maximum: number): number | null {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= minimum && value <= maximum
    ? value
    : null
}

export function parseCanonicalUintString(value: unknown, bits: 32 | 64): bigint | null {
  if (typeof value !== 'string' || !/^(0|[1-9][0-9]*)$/.test(value)) return null
  try {
    const parsed = BigInt(value)
    return parsed < (1n << BigInt(bits)) ? parsed : null
  } catch {
    return null
  }
}

export function negotiateSessionReady(event: Record<string, unknown>): NegotiatedLimits | null {
  if (event.protocol_version !== 1) return null
  const audio = record(event.audio)
  const limits = record(event.limits)
  if (!audio || !limits) return null
  if (audio.format !== 'pcm_s16le' || audio.sample_rate !== 24000 || audio.channels !== 1 || audio.bits_per_sample !== 16) return null

  const maxSegmentCodepoints = boundedInteger(limits.max_segment_codepoints, 1, MAX_SEGMENT_CODEPOINTS)
  // Four bytes are required to preserve any single Unicode scalar value.
  const maxSegmentUtf8Bytes = boundedInteger(limits.max_segment_utf8_bytes, 4, MAX_SEGMENT_UTF8_BYTES)
  const maxPendingSegments = boundedInteger(limits.max_pending_segments, 1, 8)
  const maxAudioPayloadBytes = boundedInteger(limits.max_audio_payload_bytes, 2, MAX_AUDIO_PAYLOAD_BYTES)
  if (maxSegmentCodepoints === null || maxSegmentUtf8Bytes === null || maxPendingSegments === null || maxAudioPayloadBytes === null) return null
  return { maxSegmentCodepoints, maxSegmentUtf8Bytes, maxPendingSegments, maxAudioPayloadBytes }
}

export function clampRetryAfter(value: unknown): number {
  const parsed = typeof value === 'number' && Number.isFinite(value) ? value : 100
  return Math.min(5_000, Math.max(50, Math.trunc(parsed)))
}

export function parseAudioFrame(buffer: ArrayBuffer, maximumPayloadBytes = MAX_AUDIO_PAYLOAD_BYTES): AudioFrame {
  if (buffer.byteLength < 36) throw new Error('音频帧头长度不足')
  const bytes = new Uint8Array(buffer)
  if (String.fromCharCode(...bytes.slice(0, 4)) !== 'TTS1') throw new Error('音频帧 magic 无效')
  const view = new DataView(buffer)
  const version = view.getUint16(4, true)
  const flags = view.getUint16(6, true)
  if (version !== 1) throw new Error(`不支持协议版本 ${version}`)
  if ((flags & ~3) !== 0) throw new Error('音频帧包含未知标志')
  const payloadBytes = view.getUint32(32, true)
  if (payloadBytes === 0) throw new Error('PCM 载荷不能为空')
  if (payloadBytes > maximumPayloadBytes || payloadBytes > MAX_AUDIO_PAYLOAD_BYTES) throw new Error('PCM 载荷超过接收上限')
  if (payloadBytes % 2 !== 0 || buffer.byteLength !== 36 + payloadBytes) throw new Error('PCM 载荷长度无效')
  const channels = view.getUint16(28, true)
  const bitsPerSample = view.getUint16(30, true)
  const sampleRate = view.getUint32(24, true)
  if (sampleRate !== 24000 || channels !== 1 || bitsPerSample !== 16) throw new Error('音频格式不受支持')
  const pcmBytes = buffer.slice(36)
  const pcm = new Int16Array(payloadBytes / 2)
  const pcmView = new DataView(pcmBytes)
  for (let i = 0; i < pcm.length; i += 1) pcm[i] = pcmView.getInt16(i * 2, true)
  return {
    flags, generationId: view.getBigUint64(8, true), segmentId: view.getUint32(16, true),
    chunkId: view.getUint32(20, true), sampleRate, channels, bitsPerSample, pcm,
  }
}

export function acceptAudioFrame(frame: AudioFrame, state: AudioSequenceState): void {
  if (frame.generationId !== state.generationId) throw new Error('音频帧属于非活动生成')

  if (state.completedSegments.has(frame.segmentId)) throw new Error('收到 end 后的额外音频块')

  if (state.activeSegmentId === null) {
    if (frame.segmentId !== state.nextSegmentId) throw new Error('分段 ID 非单调递增')
    if (frame.chunkId !== 0) throw new Error('首个音频块 ID 必须为 0')
    if ((frame.flags & 1) === 0) throw new Error('首个音频块必须包含 begin 标志')
    state.activeSegmentId = frame.segmentId
    state.nextChunkId = 0
  } else if (frame.segmentId !== state.activeSegmentId) {
    throw new Error('上一音频分段尚未 end，不能开始下一分段')
  }

  if (frame.chunkId !== state.nextChunkId) throw new Error('音频块 ID 非单调递增')
  if (frame.chunkId !== 0 && (frame.flags & 1) !== 0) throw new Error('begin 标志只能出现在块 0')

  state.nextChunkId += 1
  if ((frame.flags & 2) !== 0) {
    state.completedSegments.add(frame.segmentId)
    state.nextSegmentId += 1
    state.activeSegmentId = null
    state.nextChunkId = 0
  }
}

export function isAudioSequenceComplete(state: AudioSequenceState | null, expectedSegments: number): boolean {
  return state !== null && state.activeSegmentId === null && state.nextSegmentId === expectedSegments
}

function appendBounded(parts: string[], value: string, maxCodepoints: number, maxUtf8Bytes: number): void {
  let current = ''
  let currentCodepoints = 0
  let currentBytes = 0
  for (const codepoint of value) {
    const encodedBytes = textEncoder.encode(codepoint).byteLength
    if (current && (currentCodepoints + 1 > maxCodepoints || currentBytes + encodedBytes > maxUtf8Bytes)) {
      const trimmed = current.trim()
      if (trimmed) parts.push(trimmed)
      current = ''
      currentCodepoints = 0
      currentBytes = 0
    }
    current += codepoint
    currentCodepoints += 1
    currentBytes += encodedBytes
  }
  const trimmed = current.trim()
  if (trimmed) parts.push(trimmed)
}

export function splitSegments(
  text: string,
  maxCodepoints = MAX_SEGMENT_CODEPOINTS,
  maxUtf8Bytes = MAX_SEGMENT_UTF8_BYTES,
): string[] {
  const safeCodepoints = Math.min(MAX_SEGMENT_CODEPOINTS, Math.max(1, Math.trunc(maxCodepoints)))
  const safeUtf8Bytes = Math.min(MAX_SEGMENT_UTF8_BYTES, Math.max(4, Math.trunc(maxUtf8Bytes)))
  const parts: string[] = []
  for (const readablePart of text.split(/(?<=[。！？!?；;\n])/u)) {
    const trimmed = readablePart.trim()
    if (trimmed) appendBounded(parts, trimmed, safeCodepoints, safeUtf8Bytes)
  }
  return parts
}
