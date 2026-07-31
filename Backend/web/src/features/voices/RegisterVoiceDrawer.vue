<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { FileAudio, LoaderCircle, Upload, X } from '@lucide/vue'
import { registerVoice } from '@/api/client'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const voiceId = ref('')
const referenceText = ref('')
const audio = ref<File | null>(null)
const authorized = ref(false)
const submitting = ref(false)
const error = ref('')
let controller: AbortController | null = null

const valid = computed(() => /^[A-Za-z0-9_.-]{1,128}$/.test(voiceId.value) && referenceText.value.trim().length > 0 && referenceText.value.length <= 4096 && audio.value?.name.toLowerCase().endsWith('.wav') && authorized.value)

watch(() => props.open, () => {
  controller?.abort(); controller = null; submitting.value = false
  voiceId.value = ''; referenceText.value = ''; audio.value = null; authorized.value = false; error.value = ''
})

function close(): void {
  controller?.abort(); controller = null; submitting.value = false; audio.value = null
  emit('close')
}

function choose(event: Event): void {
  const files = (event.target as HTMLInputElement).files
  audio.value = files?.[0] || null
}

async function submit(): Promise<void> {
  if (!valid.value || !audio.value) return
  const request = new AbortController()
  controller = request
  submitting.value = true
  error.value = ''
  try {
    await registerVoice({ voiceId: voiceId.value, referenceText: referenceText.value.trim(), audio: audio.value, signal: request.signal })
    if (!request.signal.aborted) { emit('saved'); close() }
  } catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '注册失败'
  } finally {
    if (controller === request) { controller = null; submitting.value = false }
  }
}

onBeforeUnmount(() => { controller?.abort(); controller = null; audio.value = null })
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="drawer-scrim" @click.self="close">
      <aside class="drawer" role="dialog" aria-modal="true" aria-labelledby="register-title">
        <header><h2 id="register-title">注册声音</h2><button class="btn btn-ghost icon-btn" type="button" aria-label="关闭" @click="close"><X :size="21" /></button></header>
        <form id="voice-register-form" @submit.prevent="submit">
          <div class="field"><label for="voice-id">声音 ID *</label><input id="voice-id" v-model.trim="voiceId" class="control" maxlength="128" autocomplete="off" placeholder="例如：npc_guide_01" /><small>仅允许字母、数字、点、短横线和下划线。</small></div>
          <div class="field"><label for="reference-text">参考台词 *</label><textarea id="reference-text" v-model="referenceText" class="control" rows="7" maxlength="4096" placeholder="请逐字输入参考音频中的准确台词" /><small>{{ referenceText.length }} / 4096。台词必须与参考音频准确对应。</small></div>
          <div class="field"><label for="reference-audio">参考音频（WAV）*</label><label class="drop-zone" for="reference-audio"><FileAudio v-if="audio" :size="34" /><Upload v-else :size="34" /><strong>{{ audio?.name || '选择 WAV 文件' }}</strong><small>支持未压缩 WAV，服务端限制时长与大小</small></label><input id="reference-audio" class="visually-hidden" type="file" accept="audio/wav,.wav" @change="choose" /></div>
          <label class="authorization"><input v-model="authorized" type="checkbox" />我确认拥有该声音的合法授权，并授权在本系统中使用。</label>
          <p class="privacy">原始参考音频仅用于提取声音提示，完成后由服务端删除；持久化声纹仍属于敏感数据。</p>
          <p v-if="error" class="form-error" role="alert">{{ error }}</p>
        </form>
        <footer><button class="btn" type="button" @click="close">取消</button><button class="btn btn-primary" form="voice-register-form" type="submit" :disabled="!valid || submitting"><LoaderCircle v-if="submitting" :size="17" class="spin" />{{ submitting ? '正在注册' : '提交注册' }}</button></footer>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.drawer-scrim { position: fixed; inset: 0; z-index: 70; display: flex; justify-content: flex-end; background: rgb(13 23 34 / 28%); }
.drawer { width: min(430px, 100%); height: 100%; display: grid; grid-template-rows: auto 1fr auto; background: white; box-shadow: -12px 0 28px rgb(15 23 42 / 10%); }
header, footer { min-height: 64px; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 0 20px; border-bottom: 1px solid var(--border); } footer { border-top: 1px solid var(--border); border-bottom: 0; }.drawer h2 { margin: 0; font-size: 20px; }
form { overflow-y: auto; display: grid; align-content: start; gap: 20px; padding: 22px 20px; }.field small { color: var(--muted); font-size: 12px; line-height: 1.5; }
.drop-zone { min-height: 145px; display: grid; place-items: center; align-content: center; gap: 8px; border: 1px dashed #b9c6d4; border-radius: 8px; color: #526274; background: #fbfcfe; text-align: center; cursor: pointer; }.drop-zone:hover { border-color: var(--accent); color: var(--accent); }.drop-zone small { color: var(--muted); }
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0,0,0,0); }
.authorization { display: flex; align-items: flex-start; gap: 9px; line-height: 1.55; }.authorization input { width: 17px; height: 17px; margin-top: 2px; }.privacy { margin: -8px 0 0; padding-left: 26px; color: var(--muted); font-size: 12px; line-height: 1.6; }.form-error { margin: 0; color: var(--danger); }.spin { animation: spin .8s linear infinite; }
footer .btn { flex: 1; }
</style>
