<script setup lang="ts">
import { Check, Copy } from '@lucide/vue'
import { computed, ref } from 'vue'
import { websocketUrl } from '@/api/client'

const copied = ref('')
const baseUrl = window.location.origin
const wsUrl = websocketUrl()
const curl = computed(() => `curl -X POST "${baseUrl}/v1/tts" \\\n+  -H "Content-Type: application/json" \\\n+  -d '{"voice_id":"你的声音ID","text":"你好，世界。","language":"Chinese"}' \\\n+  --output speech.wav`)
const registerCurl = computed(() => `curl -X POST "${baseUrl}/v1/voices" \\\n+  -F "voice_id=你的声音ID" \\\n+  -F "reference_text=参考音频中的准确台词" \\\n+  -F "reference_audio=@reference.wav"`)

async function copy(id: string, value: string): Promise<void> {
  await navigator.clipboard.writeText(value); copied.value = id
  window.setTimeout(() => { if (copied.value === id) copied.value = '' }, 1500)
}

function cleanCommand(value: string): string {
  return value.replace(/\n\+\s{2}/g, '\n  ')
}
</script>

<template>
  <div class="guide-page">
    <header><h1>接口与 UE 指南</h1><p>网页和 Unreal Engine 共用同一个 FastAPI 服务与冻结的 WebSocket v1 协议。</p></header>
    <section class="panel endpoints">
      <h2>连接地址</h2>
      <dl><div><dt>HTTP 基地址</dt><dd><code>{{ baseUrl }}</code><button class="btn icon-btn" type="button" aria-label="复制 HTTP 地址" @click="copy('http', baseUrl)"><Check v-if="copied === 'http'" :size="16" /><Copy v-else :size="16" /></button></dd></div><div><dt>流式 WebSocket</dt><dd><code>{{ wsUrl }}</code><button class="btn icon-btn" type="button" aria-label="复制 WebSocket 地址" @click="copy('ws', wsUrl)"><Check v-if="copied === 'ws'" :size="16" /><Copy v-else :size="16" /></button></dd></div></dl>
    </section>
    <div class="guide-grid">
      <section class="panel code-panel"><header><h2>生成 WAV</h2><button class="btn" type="button" @click="copy('tts', cleanCommand(curl))"><Check v-if="copied === 'tts'" :size="16" /><Copy v-else :size="16" />复制</button></header><pre>{{ cleanCommand(curl) }}</pre></section>
      <section class="panel code-panel"><header><h2>注册声音</h2><button class="btn" type="button" @click="copy('voice', cleanCommand(registerCurl))"><Check v-if="copied === 'voice'" :size="16" /><Copy v-else :size="16" />复制</button></header><pre>{{ cleanCommand(registerCurl) }}</pre></section>
    </div>
    <section class="panel ue-guide"><h2>UE StreamingTTS 插件配置</h2><ol><li>在组件的“服务器 WebSocket 地址”填写上方流式地址。</li><li>“声音 ID”填写声音库中已经注册并持久化的 ID。</li><li>协议固定输出 PCM16 小端、24 kHz、单声道；插件会按 36 字节帧头校验并播放。</li><li>LLM 的完整可读片段使用 <code>segment.commit</code>；对话被打断时先发送 <code>turn.cancel</code>。</li></ol><p class="notice">本机部署默认没有鉴权。不要直接暴露到公网；局域网开放前应先补充访问令牌与 TLS。</p></section>
  </div>
</template>

<style scoped>
.guide-page { max-width: 1160px; margin: 0 auto; display: grid; gap: 16px; }.guide-page > header { margin: 4px 4px 2px; }.guide-page > header h1 { margin: 0 0 7px; font-size: 24px; }.guide-page > header p { margin: 0; color: var(--muted); }.endpoints, .ue-guide { padding: 20px; }.endpoints h2, .ue-guide h2 { margin: 0 0 18px; font-size: 17px; }.endpoints dl { margin: 0; display: grid; gap: 14px; }.endpoints dl > div { display: grid; grid-template-columns: 150px 1fr; align-items: center; gap: 10px; }.endpoints dt { font-weight: 600; }.endpoints dd { min-width: 0; margin: 0; display: grid; grid-template-columns: 1fr auto; gap: 8px; }.endpoints code { min-width: 0; overflow: auto; padding: 11px 13px; border-radius: 6px; background: #f3f6f9; white-space: nowrap; }.guide-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }.code-panel { min-width: 0; overflow: hidden; }.code-panel header { height: 56px; display: flex; align-items: center; justify-content: space-between; padding: 0 16px; border-bottom: 1px solid var(--border); }.code-panel h2 { margin: 0; font-size: 16px; }.code-panel pre { min-height: 170px; margin: 0; overflow: auto; padding: 18px; color: #dce8f5; background: #182433; font: 12px/1.7 Consolas, monospace; white-space: pre-wrap; }.ue-guide ol { margin: 0; padding-left: 22px; line-height: 2; }.notice { margin: 18px 0 0; padding: 12px 14px; border-left: 3px solid var(--warning); background: #fffaf1; color: #715420; }.ue-guide code { padding: 2px 5px; background: #eef3f7; }
@media (max-width: 760px) { .guide-grid { grid-template-columns: 1fr; }.endpoints dl > div { grid-template-columns: 1fr; }.endpoints dd { grid-template-columns: minmax(0, 1fr) auto; } }
</style>
