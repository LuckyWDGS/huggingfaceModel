import { describe, expect, it } from 'vitest'
import {
  acceptAudioFrame,
  clampRetryAfter,
  isAudioSequenceComplete,
  negotiateSessionReady,
  parseAudioFrame,
  parseCanonicalUintString,
  splitSegments,
  type AudioSequenceState,
} from '../src/features/streaming/protocol'

function frame(payload = new Uint8Array([0, 0, 255, 127])): ArrayBuffer {
  const buffer = new ArrayBuffer(36 + payload.length)
  const bytes = new Uint8Array(buffer)
  bytes.set([84, 84, 83, 49])
  bytes.set(payload, 36)
  const view = new DataView(buffer)
  view.setUint16(4, 1, true); view.setUint16(6, 3, true); view.setBigUint64(8, 42n, true)
  view.setUint32(16, 2, true); view.setUint32(20, 0, true); view.setUint32(24, 24000, true)
  view.setUint16(28, 1, true); view.setUint16(30, 16, true); view.setUint32(32, payload.length, true)
  return buffer
}

function withIds(segment: number, chunk: number, flags: number, generation = 42n): ReturnType<typeof parseAudioFrame> {
  const data = frame(); const view = new DataView(data)
  view.setBigUint64(8, generation, true); view.setUint32(16, segment, true); view.setUint32(20, chunk, true); view.setUint16(6, flags, true)
  return parseAudioFrame(data)
}

describe('PCM binary protocol', () => {
  it('parses the exact 36 byte little-endian header', () => {
    const parsed = parseAudioFrame(frame())
    expect(parsed.generationId).toBe(42n)
    expect(parsed.segmentId).toBe(2)
    expect(parsed.sampleRate).toBe(24000)
    expect(Array.from(parsed.pcm)).toEqual([0, 32767])
  })
  it('rejects a mismatched payload length', () => {
    const data = frame(); new DataView(data).setUint32(32, 999, true)
    expect(() => parseAudioFrame(data)).toThrow('载荷长度')
  })
  it('rejects unknown flags', () => {
    const data = frame(); new DataView(data).setUint16(6, 8, true)
    expect(() => parseAudioFrame(data)).toThrow('未知标志')
  })
  it('enforces generation, segment and chunk ordering through end', () => {
    const state: AudioSequenceState = { generationId: 42n, nextSegmentId: 0, activeSegmentId: null, nextChunkId: 0, completedSegments: new Set() }
    acceptAudioFrame(withIds(0, 0, 1), state)
    acceptAudioFrame(withIds(0, 1, 2), state)
    expect(() => acceptAudioFrame(withIds(0, 2, 0), state)).toThrow('end 后')
    expect(() => acceptAudioFrame(withIds(2, 0, 1), state)).toThrow('分段 ID')
    expect(() => acceptAudioFrame(withIds(1, 0, 1, 43n), state)).toThrow('非活动生成')
    acceptAudioFrame(withIds(1, 0, 3), state)
    expect(isAudioSequenceComplete(state, 2)).toBe(true)
  })
  it('rejects begin on a nonzero chunk and wrong sample rate', () => {
    const state: AudioSequenceState = { generationId: 42n, nextSegmentId: 0, activeSegmentId: null, nextChunkId: 0, completedSegments: new Set() }
    acceptAudioFrame(withIds(0, 0, 1), state)
    expect(() => acceptAudioFrame(withIds(0, 1, 1), state)).toThrow('begin')
    const data = frame(); new DataView(data).setUint32(24, 16000, true)
    expect(() => parseAudioFrame(data)).toThrow('格式')
  })
  it('requires non-empty PCM, begin on chunk zero, and end before the next segment', () => {
    const empty = frame(new Uint8Array())
    expect(() => parseAudioFrame(empty)).toThrow('不能为空')

    const state: AudioSequenceState = { generationId: 42n, nextSegmentId: 0, activeSegmentId: null, nextChunkId: 0, completedSegments: new Set() }
    expect(() => acceptAudioFrame(withIds(0, 0, 0), state)).toThrow('begin')
    acceptAudioFrame(withIds(0, 0, 1), state)
    expect(() => acceptAudioFrame(withIds(1, 0, 3), state)).toThrow('尚未 end')
    expect(isAudioSequenceComplete(state, 1)).toBe(false)
  })
})

describe('text segmentation', () => {
  it('keeps readable Chinese punctuation segments', () => {
    expect(splitSegments('你好。欢迎！\n下一行')).toEqual(['你好。', '欢迎！', '下一行'])
  })
  it('hard-splits by Unicode code points and UTF-8 bytes without cutting emoji', () => {
    const emoji = '🙂'.repeat(513)
    const segments = splitSegments(emoji, 512, 2048)
    expect(segments).toHaveLength(2)
    expect(Array.from(segments[0])).toHaveLength(512)
    expect(new TextEncoder().encode(segments[0]).byteLength).toBe(2048)
    expect(segments[1]).toBe('🙂')
    expect(splitSegments('中文中文', 512, 6)).toEqual(['中文', '中文'])
  })
})

describe('control protocol negotiation', () => {
  const ready = {
    type: 'session.ready',
    protocol_version: 1,
    audio: { format: 'pcm_s16le', sample_rate: 24000, channels: 1, bits_per_sample: 16 },
    limits: { max_segment_codepoints: 512, max_segment_utf8_bytes: 2048, max_pending_segments: 8, max_audio_payload_bytes: 1_048_576 },
  }

  it('accepts only canonical string IDs within the declared width', () => {
    expect(parseCanonicalUintString('0', 32)).toBe(0n)
    expect(parseCanonicalUintString('18446744073709551615', 64)).toBe(18_446_744_073_709_551_615n)
    for (const invalid of [0, '00', '+1', '-1', '1.0', '18446744073709551616']) {
      expect(parseCanonicalUintString(invalid, 64)).toBeNull()
    }
  })

  it('requires the exact frozen audio format and bounded limits', () => {
    expect(negotiateSessionReady(ready)).toEqual({
      maxSegmentCodepoints: 512,
      maxSegmentUtf8Bytes: 2048,
      maxPendingSegments: 8,
      maxAudioPayloadBytes: 1_048_576,
    })
    expect(negotiateSessionReady({ ...ready, protocol_version: 2 })).toBeNull()
    expect(negotiateSessionReady({ ...ready, audio: { ...ready.audio, sample_rate: 16000 } })).toBeNull()
    expect(negotiateSessionReady({ ...ready, limits: { ...ready.limits, max_audio_payload_bytes: 1_048_577 } })).toBeNull()
  })

  it('clamps retry delays to a safe timer range', () => {
    expect(clampRetryAfter(-1)).toBe(50)
    expect(clampRetryAfter(250)).toBe(250)
    expect(clampRetryAfter(999_999)).toBe(5000)
    expect(clampRetryAfter('100')).toBe(100)
  })
})
