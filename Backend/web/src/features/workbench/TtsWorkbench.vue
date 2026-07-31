<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Clock3, Download, LoaderCircle, Pause, Play, RotateCcw, Volume2 } from '@lucide/vue'
import { synthesize } from '@/api/client'
import { useAudioResult } from '@/audio/useAudioResult'
import type { VoiceInfo } from '@/api/types'
import { formatDurationMs } from '@/utils/duration'

const props = defineProps<{ voices: readonly VoiceInfo[]; compact?: boolean }>()
const voiceId = ref('')
const text = ref('')
const language = ref('Chinese')
const busy = ref(false)
const error = ref('')
const runningElapsedMs = ref(0)
const completedElapsedMs = ref<number | null>(null)
const audio = useAudioResult()
let controller: AbortController | null = null
let elapsedTimer: number | null = null

watch(() => props.voices, (items) => {
  if (!items.some((item) => item.voice_id === voiceId.value)) voiceId.value = items[0]?.voice_id || ''
}, { immediate: true })

const valid = computed(() => Boolean(voiceId.value && text.value.trim() && !busy.value && text.value.length <= 512))

function stopElapsedTimer(): void {
  if (elapsedTimer !== null) window.clearInterval(elapsedTimer)
  elapsedTimer = null
}

async function generate(): Promise<void> {
  if (!valid.value) return
  controller?.abort()
  const request = new AbortController()
  controller = request
  const startedAt = performance.now()
  stopElapsedTimer()
  runningElapsedMs.value = 0
  completedElapsedMs.value = null
  elapsedTimer = window.setInterval(() => { runningElapsedMs.value = performance.now() - startedAt }, 100)
  busy.value = true
  error.value = ''
  audio.clear()
  try {
    const result = await synthesize({ voiceId: voiceId.value, text: text.value.trim(), language: language.value, signal: request.signal })
    if (controller !== request || request.signal.aborted) return
    audio.setBlob(result.blob)
    completedElapsedMs.value = result.serverElapsedMs ?? performance.now() - startedAt
  } catch (cause) {
    if (!request.signal.aborted && controller === request) error.value = cause instanceof Error ? cause.message : '语音生成失败'
  } finally {
    if (controller === request) {
      stopElapsedTimer()
      runningElapsedMs.value = performance.now() - startedAt
      controller = null
      busy.value = false
    }
  }
}

function reset(): void {
  controller?.abort()
  controller = null
  stopElapsedTimer()
  text.value = ''
  error.value = ''
  runningElapsedMs.value = 0
  completedElapsedMs.value = null
  audio.clear()
}

onBeforeUnmount(() => { controller?.abort(); stopElapsedTimer() })
</script>

<template>
  <section :class="['panel', 'workbench', { compact }]">
    <header><h2 class="panel-title"><Volume2 :size="18" aria-hidden="true" />TTS 快速工作台</h2></header>
    <div v-if="voices.length" class="workbench-body">
      <div class="field voice-field">
        <label for="tts-voice">选择声音</label>
        <select id="tts-voice" v-model="voiceId" class="control">
          <option v-for="voice in voices" :key="voice.voice_id" :value="voice.voice_id">{{ voice.display_name || voice.voice_id }}</option>
        </select>
      </div>
      <div class="field language-field">
        <label for="tts-language">语言</label>
        <select id="tts-language" v-model="language" class="control">
          <option value="Chinese">中文</option><option value="English">英语</option>
          <option value="Japanese">日语</option><option value="Korean">韩语</option>
        </select>
      </div>
      <div class="field text-field">
        <label for="tts-text">输入文本</label>
        <textarea id="tts-text" v-model="text" class="control" rows="compact ? 4 : 7" maxlength="512" placeholder="输入需要合成的文字（最多 512 个字符）" />
        <span class="counter">{{ text.length }} / 512</span>
      </div>
      <p v-if="error" class="inline-error" role="alert">{{ error }}</p>
      <div class="actions">
        <span v-if="busy || completedElapsedMs !== null" class="duration" role="status"><Clock3 :size="16" />{{ busy ? `已等待 ${formatDurationMs(runningElapsedMs)}` : `本次生成耗时 ${formatDurationMs(completedElapsedMs || 0)}` }}</span>
        <button class="btn" type="button" :disabled="busy" @click="reset"><RotateCcw :size="16" />重置</button>
        <button class="btn btn-primary" type="button" :disabled="!valid" @click="generate">
          <LoaderCircle v-if="busy" :size="17" class="spin" /><Volume2 v-else :size="17" />{{ busy ? '正在生成' : '生成语音' }}
        </button>
      </div>
      <div v-if="audio.audioUrl.value" class="result" aria-live="polite">
        <button class="btn icon-btn" type="button" :aria-label="audio.playing.value ? '暂停' : '播放'" @click="audio.toggle">
          <Pause v-if="audio.playing.value" :size="18" /><Play v-else :size="18" />
        </button>
        <audio :src="audio.audioUrl.value" controls preload="metadata" />
        <a class="btn" :href="audio.audioUrl.value" :download="`${voiceId}.wav`"><Download :size="16" />下载 WAV</a>
      </div>
    </div>
    <div v-else class="empty">
      <p>声音库为空，请先注册一个有权使用的参考声音。</p>
    </div>
  </section>
</template>

<style scoped>
.workbench > header { padding: 14px 16px; border-bottom: 1px solid var(--border); }
.workbench-body { display: grid; grid-template-columns: 1fr 190px; gap: 14px 16px; padding: 16px; }
.text-field { grid-column: 1 / -1; position: relative; }
.counter { justify-self: end; color: var(--muted); font-size: 12px; }
.actions { grid-column: 1 / -1; display: flex; justify-content: flex-end; gap: 10px; }
.duration { margin-right: auto; display: inline-flex; align-items: center; gap: 6px; color: var(--muted); font-size: 13px; }
.result { grid-column: 1 / -1; display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 10px; padding-top: 14px; border-top: 1px solid var(--border); }
.result audio { width: 100%; height: 40px; }
.inline-error { grid-column: 1 / -1; margin: 0; color: var(--danger); }
.spin { animation: spin .8s linear infinite; }
@media (max-width: 650px) {
  .workbench-body { grid-template-columns: 1fr; }
  .voice-field, .language-field, .text-field, .actions, .result { grid-column: 1; }
  .result { grid-template-columns: auto 1fr; }
  .result .btn:last-child { grid-column: 1 / -1; }
}
</style>
