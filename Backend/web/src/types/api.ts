export interface VoiceInfo {
  voice_id: string
  display_name?: string | null
  language?: string | null
  created_at?: string | null
  updated_at?: string | null
  compatible?: boolean | null
}

export interface VoiceListResponse {
  count: number
  voices: VoiceInfo[]
}

export interface StoreDiagnostic {
  file: string
  code: string
  message: string
}

export interface HealthResponse {
  live: boolean
  ready: boolean
  model: { state: string; message: string; model_id: string }
  voices_cached: number
  pending_inference_jobs: number
  active_connections: number
  audio: { format: string; sample_rate: number; channels: number; bits_per_sample: number }
  voice_store: {
    enabled: boolean
    restored: number
    skipped: number
    diagnostics: readonly StoreDiagnostic[]
  }
}

export interface ApiErrorBody {
  detail?: { code?: string; message?: string; retryable?: boolean } | string
}
