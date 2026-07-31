import type { ApiErrorBody, HealthResponse, VoiceListResponse } from '@/types/api'
import { parseElapsedHeader } from '@/utils/duration'

export class ApiError extends Error {
  constructor(message: string, public readonly status: number, public readonly code = 'request_failed') {
    super(message)
  }
}

async function readError(response: Response): Promise<ApiError> {
  let body: ApiErrorBody | undefined
  try { body = await response.json() as ApiErrorBody } catch { /* non-JSON response */ }
  const detail = body?.detail
  const message = typeof detail === 'object' ? detail.message : detail
  const code = typeof detail === 'object' ? detail.code : undefined
  return new ApiError(message || `请求失败（HTTP ${response.status}）`, response.status, code)
}

async function checked(response: Response): Promise<Response> {
  if (!response.ok) throw await readError(response)
  return response
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return (await checked(await fetch('/health', { signal }))).json()
}

export async function getVoices(signal?: AbortSignal): Promise<VoiceListResponse> {
  return (await checked(await fetch('/v1/voices', { signal }))).json()
}

export async function registerVoice(input: {
  voiceId: string
  referenceText: string
  audio: File
  signal?: AbortSignal
}): Promise<{ voice_id: string; cached: boolean }> {
  const form = new FormData()
  form.set('voice_id', input.voiceId)
  form.set('reference_text', input.referenceText)
  form.set('reference_audio', input.audio)
  return (await checked(await fetch('/v1/voices', { method: 'POST', body: form, signal: input.signal }))).json()
}

export async function deleteVoice(voiceId: string): Promise<void> {
  await checked(await fetch(`/v1/voices/${encodeURIComponent(voiceId)}`, { method: 'DELETE' }))
}

export async function synthesize(input: {
  voiceId: string
  text: string
  language: string
  signal?: AbortSignal
}): Promise<{ blob: Blob; serverElapsedMs: number | null }> {
  const response = await checked(await fetch('/v1/tts', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ voice_id: input.voiceId, text: input.text, language: input.language }),
    signal: input.signal,
  }))
  return {
    blob: await response.blob(),
    serverElapsedMs: parseElapsedHeader(response.headers.get('x-tts-elapsed-ms')),
  }
}

export function websocketUrl(): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${window.location.host}/v1/tts/stream`
}
