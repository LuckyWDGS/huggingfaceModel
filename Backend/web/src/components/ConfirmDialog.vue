<script setup lang="ts">
import { AlertTriangle, X } from '@lucide/vue'

defineProps<{ open: boolean; title: string; message: string; confirmText?: string; busy?: boolean }>()
defineEmits<{ confirm: []; cancel: [] }>()
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="scrim" @click.self="$emit('cancel')">
      <section class="dialog" role="alertdialog" aria-modal="true" :aria-label="title">
        <header>
          <span class="danger-icon"><AlertTriangle :size="20" aria-hidden="true" /></span>
          <h2>{{ title }}</h2>
          <button class="btn btn-ghost icon-btn" type="button" aria-label="关闭" @click="$emit('cancel')"><X :size="20" /></button>
        </header>
        <p>{{ message }}</p>
        <footer>
          <button class="btn" type="button" :disabled="busy" @click="$emit('cancel')">取消</button>
          <button class="btn btn-danger" type="button" :disabled="busy" @click="$emit('confirm')">
            <span v-if="busy" class="spinner" aria-hidden="true" />{{ confirmText || '确认删除' }}
          </button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.scrim { position: fixed; inset: 0; z-index: 80; display: grid; place-items: center; padding: 20px; background: rgb(13 23 34 / 45%); }
.dialog { width: min(430px, 100%); border: 1px solid var(--border); border-radius: 10px; background: white; box-shadow: var(--shadow); padding: 20px; }
header { display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 10px; }
h2 { margin: 0; font-size: 17px; }
p { margin: 18px 0 24px; color: var(--muted); line-height: 1.7; overflow-wrap: anywhere; }
footer { display: flex; justify-content: flex-end; gap: 10px; }
.danger-icon { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 50%; color: var(--danger); background: #fff0f1; }
</style>
