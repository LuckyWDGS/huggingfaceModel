import { computed, onBeforeUnmount, ref } from 'vue'
import { getHealth, getVoices } from '@/services/api'
import type { HealthResponse, VoiceInfo } from '@/types/api'

const health = ref<HealthResponse | null>(null)
const voices = ref<VoiceInfo[]>([])
const loading = ref(false)
const error = ref('')
let serial = 0

export function useServiceData() {
  let controller: AbortController | null = null

  async function refresh(): Promise<void> {
    const requestSerial = ++serial
    controller?.abort()
    controller = new AbortController()
    loading.value = true
    error.value = ''
    try {
      const [nextHealth, nextVoices] = await Promise.all([
        getHealth(controller.signal), getVoices(controller.signal),
      ])
      if (requestSerial !== serial) return
      health.value = nextHealth
      voices.value = nextVoices.voices
    } catch (cause) {
      if (controller.signal.aborted || requestSerial !== serial) return
      error.value = cause instanceof Error ? cause.message : '无法连接 TTS 服务'
    } finally {
      if (requestSerial === serial) loading.value = false
    }
  }

  onBeforeUnmount(() => controller?.abort())
  return {
    health, voices, loading,
    error, online: computed(() => Boolean(health.value?.live) && !error.value), refresh,
  }
}
