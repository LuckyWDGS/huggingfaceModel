<script setup lang="ts">
import type { VoiceInfo } from '@/api/types'
import TtsWorkbench from './TtsWorkbench.vue'
defineProps<{ voices: readonly VoiceInfo[] }>()
</script>

<template>
  <div class="page">
    <div class="page-heading"><div><h1>TTS 工作台</h1><p>使用已注册声音生成、试听并下载 WAV 音频。</p></div></div>
    <TtsWorkbench :voices="voices" />
  </div>
</template>

<style scoped>
.page { max-width: 1060px; margin: 0 auto; }
.page-heading { margin: 4px 4px 18px; }
h1 { margin: 0 0 7px; font-size: 24px; } p { margin: 0; color: var(--muted); }
</style>
