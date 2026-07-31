<script setup lang="ts">
import { Cpu, Library, RadioTower, RefreshCw, Server, ShieldCheck } from '@lucide/vue'
import TtsWorkbench from '@/features/workbench/TtsWorkbench.vue'
import StatePanel from '@/components/StatePanel.vue'
import type { PageId } from '@/layouts/AppShell.vue'
import type { HealthResponse, VoiceInfo } from '@/api/types'

defineProps<{ health: Readonly<HealthResponse> | null; voices: readonly VoiceInfo[]; loading: boolean }>()
defineEmits<{ refresh: []; navigate: [page: PageId] }>()

function displayModelId(modelId: string): string {
  if (!/^(?:[A-Za-z]:[\\/]|\/)/.test(modelId)) return modelId
  return modelId.replace(/\\/g, '/').split('/').filter(Boolean).pop() || '本地模型'
}
</script>

<template>
  <div class="overview">
    <section class="panel health-panel">
      <StatePanel v-if="loading && !health" kind="loading" message="正在读取服务状态…" />
      <div v-else-if="health" class="metrics">
        <article><Server :size="24" /><div><strong>模型状态</strong><span><i :class="['status-dot', { ok: health.ready }]" />{{ health.model.state }}</span><small>{{ displayModelId(health.model.model_id) }}</small></div></article>
        <article><Cpu :size="24" /><div><strong>推理队列</strong><span>{{ health.pending_inference_jobs }} 个任务</span><small>WebSocket 连接 {{ health.active_connections }}</small></div></article>
        <article><Library :size="24" /><div><strong>声音缓存</strong><span>{{ health.voices_cached }} 个声音</span><small>启动恢复 {{ health.voice_store.restored }} 个</small></div></article>
        <article><ShieldCheck :size="24" /><div><strong>音频协议</strong><span>{{ health.audio.sample_rate }} Hz · {{ health.audio.channels }} 声道</span><small>{{ health.audio.format }} / {{ health.audio.bits_per_sample }} bit</small></div></article>
      </div>
      <StatePanel v-else kind="offline" message="无法读取服务状态" @retry="$emit('refresh')" />
    </section>

    <div class="toolbar">
      <h1>概览</h1><button class="btn" type="button" :disabled="loading" @click="$emit('refresh')"><RefreshCw :size="16" />刷新状态</button>
    </div>
    <div class="main-grid">
      <TtsWorkbench :voices="voices" compact />
      <section class="panel voices-preview">
        <header><h2 class="panel-title"><Library :size="18" />声音库</h2><button class="btn btn-ghost" type="button" @click="$emit('navigate', 'voices')">管理声音</button></header>
        <ul v-if="voices.length">
          <li v-for="voice in voices.slice(0, 6)" :key="voice.voice_id"><span class="voice-dot">{{ voice.voice_id.slice(0, 1).toUpperCase() }}</span><span><strong>{{ voice.display_name || voice.voice_id }}</strong><small v-if="voice.display_name">{{ voice.voice_id }}</small></span></li>
        </ul>
        <div v-else class="empty">尚未注册声音</div>
      </section>
    </div>

    <section class="panel stream-callout">
      <RadioTower :size="24" /><div><h2>流式调试</h2><p>通过冻结的 WebSocket v1 协议逐段发送文本并实时播放 PCM 音频。</p></div>
      <button class="btn" type="button" @click="$emit('navigate', 'streaming')">打开调试器</button>
    </section>
  </div>
</template>

<style scoped>
.overview { display: grid; gap: 14px; max-width: 1420px; margin: 0 auto; }
.health-panel { overflow: hidden; }
.metrics { display: grid; grid-template-columns: repeat(4, 1fr); padding: 18px 8px; }
.metrics article { min-width: 0; display: flex; gap: 14px; padding: 0 20px; border-right: 1px solid var(--border); }
.metrics article:last-child { border-right: 0; }
.metrics svg { flex: 0 0 auto; }
.metrics div { min-width: 0; display: grid; gap: 7px; }
.metrics span { display: flex; align-items: center; gap: 7px; }.metrics small { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.toolbar { display: flex; align-items: center; justify-content: space-between; }.toolbar h1 { margin: 0; font-size: 22px; }
.main-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(320px, .85fr); gap: 14px; }
.voices-preview header { height: 54px; display: flex; align-items: center; justify-content: space-between; padding: 0 16px; border-bottom: 1px solid var(--border); }
.voices-preview ul { list-style: none; margin: 0; padding: 4px 16px; }
.voices-preview li { display: flex; align-items: center; gap: 11px; min-height: 58px; border-bottom: 1px solid #edf1f5; }
.voices-preview li:last-child { border: 0; }.voices-preview li > span:last-child { min-width: 0; display: grid; gap: 2px; }.voices-preview small { color: var(--muted); }
.voice-dot { width: 32px; height: 32px; display: grid; place-items: center; border-radius: 50%; color: #0c66ba; background: var(--accent-soft); font-weight: 700; }
.stream-callout { display: flex; align-items: center; gap: 14px; padding: 18px; }.stream-callout h2 { margin: 0 0 5px; font-size: 16px; }.stream-callout p { margin: 0; color: var(--muted); }.stream-callout .btn { margin-left: auto; }
@media (max-width: 1000px) { .metrics { grid-template-columns: 1fr 1fr; row-gap: 20px; }.metrics article:nth-child(2) { border-right: 0; }.main-grid { grid-template-columns: 1fr; } }
@media (max-width: 600px) { .metrics { grid-template-columns: 1fr; }.metrics article { padding: 12px 16px; border-right: 0; border-bottom: 1px solid var(--border); }.metrics article:last-child { border-bottom: 0; }.stream-callout { align-items: flex-start; flex-wrap: wrap; }.stream-callout .btn { width: 100%; margin: 0; } }
</style>
