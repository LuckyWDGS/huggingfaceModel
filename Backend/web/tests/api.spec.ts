import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getHealth, registerVoice, synthesize } from '../src/services/api'

afterEach(() => vi.unstubAllGlobals())

describe('API client', () => {
  it('posts TTS JSON and returns the real blob', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(['wav']), { status: 200, headers: { 'content-type': 'audio/wav', 'x-tts-elapsed-ms': '1234.5' } }))
    vi.stubGlobal('fetch', fetchMock)
    const result = await synthesize({ voiceId: 'npc', text: '你好', language: 'Chinese' })
    expect(fetchMock).toHaveBeenCalledWith('/v1/tts', expect.objectContaining({ method: 'POST', body: JSON.stringify({ voice_id: 'npc', text: '你好', language: 'Chinese' }) }))
    expect(result.serverElapsedMs).toBe(1234.5)
    expect(await result.blob.text()).toBe('wav')
  })

  it('builds the multipart registration field names expected by FastAPI', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ voice_id: 'npc', cached: true }), { status: 201 }))
    vi.stubGlobal('fetch', fetchMock)
    await registerVoice({ voiceId: 'npc', referenceText: '台词', audio: new File(['RIFF'], 'voice.wav') })
    const init = fetchMock.mock.calls[0][1] as RequestInit
    const form = init.body as FormData
    expect(form.get('voice_id')).toBe('npc'); expect(form.get('reference_text')).toBe('台词'); expect((form.get('reference_audio') as File).name).toBe('voice.wav')
  })

  it('surfaces structured backend errors without inventing fallback state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: { code: 'model_unavailable', message: 'Model is unavailable.' } }), { status: 503, headers: { 'content-type': 'application/json' } })))
    await expect(getHealth()).rejects.toMatchObject({ status: 503, code: 'model_unavailable', message: 'Model is unavailable.' } satisfies Partial<ApiError>)
  })
})
