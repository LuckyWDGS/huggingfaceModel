<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { Library, Play, Plus, RefreshCw, Trash2 } from '@lucide/vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import RegisterVoiceDrawer from './RegisterVoiceDrawer.vue'
import { deleteVoice, synthesize } from '@/api/client'
import type { VoiceInfo } from '@/api/types'
import { formatDurationMs } from '@/utils/duration'

defineProps<{ voices: readonly VoiceInfo[]; loading: boolean }>()
const emit = defineEmits<{ refresh: [] }>()
const drawerOpen = ref(false)
const deleteTarget = ref('')
const busyDelete = ref(false)
const error = ref('')
const previewNotice = ref('')
let previewAudio: HTMLAudioElement | null = null
let previewUrl = ''
let previewController: AbortController | null = null
let previewRequest = 0
let disposed = false

function clearPreview(): void {
  previewController?.abort(); previewController = null
  previewAudio?.pause(); previewAudio = null
  if (previewUrl) URL.revokeObjectURL(previewUrl)
  previewUrl = ''
}

async function confirmDelete(): Promise<void> {
  if (!deleteTarget.value) return
  busyDelete.value = true; error.value = ''
  try { await deleteVoice(deleteTarget.value); deleteTarget.value = ''; emit('refresh') }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '删除失败' }
  finally { busyDelete.value = false }
}

async function audition(voiceId: string): Promise<void> {
  clearPreview(); error.value = ''; previewNotice.value = ''
  const request = ++previewRequest
  const controller = new AbortController()
  previewController = controller
  const startedAt = performance.now()
  try {
    const result = await synthesize({ voiceId, text: '你好，这是一段声音试听。', language: 'Chinese', signal: controller.signal })
    if (disposed || controller.signal.aborted || request !== previewRequest) return
    const nextUrl = URL.createObjectURL(result.blob)
    const nextAudio = new Audio(nextUrl)
    if (disposed || controller.signal.aborted || request !== previewRequest) {
      URL.revokeObjectURL(nextUrl)
      return
    }
    previewUrl = nextUrl
    previewAudio = nextAudio
    previewController = null
    nextAudio.addEventListener('ended', clearPreview, { once: true })
    await nextAudio.play()
    previewNotice.value = `试听生成耗时 ${formatDurationMs(result.serverElapsedMs ?? performance.now() - startedAt)}`
  } catch (cause) {
    if (!controller.signal.aborted && !disposed && request === previewRequest) {
      clearPreview(); error.value = cause instanceof Error ? cause.message : '试听失败'
    }
  }
}

onBeforeUnmount(() => { disposed = true; previewRequest += 1; clearPreview() })
</script>

<template>
  <div class="voice-page">
    <header class="page-heading">
      <div><h1>声音库</h1><p>声音注册后自动保存，服务重启时自动恢复。仅注册拥有合法授权的参考声音。</p></div>
      <div><button class="btn" type="button" :disabled="loading" @click="$emit('refresh')"><RefreshCw :size="16" />刷新</button><button class="btn btn-primary" type="button" @click="drawerOpen = true"><Plus :size="17" />注册声音</button></div>
    </header>
    <p v-if="error" class="error-banner" role="alert">{{ error }}</p>
    <p v-if="previewNotice" class="success-banner" role="status">{{ previewNotice }}</p>
    <section class="panel table-panel">
      <div class="table-wrap">
        <table>
          <thead><tr><th>声音 ID</th><th>目录状态</th><th class="action-col">试听</th><th class="action-col">删除</th></tr></thead>
          <tbody>
            <tr v-for="voice in voices" :key="voice.voice_id">
              <td><strong>{{ voice.voice_id }}</strong></td>
              <td><span class="compat">已注册</span></td>
              <td><button class="btn icon-btn" type="button" :aria-label="`试听 ${voice.voice_id}`" @click="audition(voice.voice_id)"><Play :size="16" /></button></td>
              <td><button class="btn icon-btn" type="button" :aria-label="`删除 ${voice.voice_id}`" @click="deleteTarget = voice.voice_id"><Trash2 :size="16" /></button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="loading && !voices.length" class="empty">正在读取声音库…</div>
      <div v-else-if="!voices.length" class="empty"><div><Library :size="38" /><p>暂无已注册声音，请先注册。</p></div></div>
      <footer v-if="voices.length">共 {{ voices.length }} 个声音</footer>
    </section>
    <RegisterVoiceDrawer :open="drawerOpen" @close="drawerOpen = false" @saved="$emit('refresh')" />
    <ConfirmDialog :open="Boolean(deleteTarget)" title="删除声音" :message="`确定要永久删除声音“${deleteTarget}”吗？服务重启后也不会恢复。`" :busy="busyDelete" @cancel="deleteTarget = ''" @confirm="confirmDelete" />
  </div>
</template>

<style scoped>
.voice-page { max-width: 1320px; margin: 0 auto; }.page-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: 20px; margin: 4px 6px 18px; }.page-heading h1 { margin: 0 0 7px; font-size: 24px; }.page-heading p { margin: 0; color: var(--muted); }.page-heading > div:last-child { display: flex; gap: 10px; }
.table-panel { overflow: hidden; }.table-wrap { overflow-x: auto; }table { width: 100%; border-collapse: collapse; }th, td { height: 58px; padding: 0 16px; border-bottom: 1px solid var(--border); text-align: left; white-space: nowrap; }th { height: 52px; background: #fbfcfd; font-size: 13px; }.action-col { width: 70px; text-align: center; }td:nth-last-child(-n+2) { text-align: center; }.compat { display: inline-block; padding: 3px 8px; border-radius: 4px; color: #148756; background: #e9f8f0; font-size: 12px; }.compat.bad { color: var(--danger); background: #fff0f1; }.table-panel footer { padding: 15px 18px; color: var(--muted); text-align: right; }.empty > div { display: grid; justify-items: center; gap: 8px; }
.success-banner { margin-bottom: 16px; padding: 12px 14px; color: #0f754b; border: 1px solid #bfe5d2; background: #effaf4; border-radius: 8px; }
@media (max-width: 650px) { .page-heading { display: grid; }.page-heading > div:last-child { width: 100%; }.page-heading .btn { flex: 1; }th, td { padding: 0 12px; }.table-panel { border-radius: 8px; } }
</style>
