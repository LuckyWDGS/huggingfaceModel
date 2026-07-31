<script setup lang="ts">
import { AlertCircle, LoaderCircle, RefreshCw, WifiOff } from '@lucide/vue'

defineProps<{ kind: 'loading' | 'error' | 'empty' | 'offline'; message: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="state" role="status">
    <LoaderCircle v-if="kind === 'loading'" :size="30" class="spinner-icon" aria-hidden="true" />
    <WifiOff v-else-if="kind === 'offline'" :size="30" aria-hidden="true" />
    <AlertCircle v-else :size="30" aria-hidden="true" />
    <p>{{ message }}</p>
    <button v-if="kind === 'error' || kind === 'offline'" class="btn" type="button" @click="$emit('retry')">
      <RefreshCw :size="16" aria-hidden="true" />重试
    </button>
  </div>
</template>

<style scoped>
.state { min-height: 180px; display: grid; place-items: center; align-content: center; gap: 12px; color: var(--muted); text-align: center; }
.state p { margin: 0; }
.spinner-icon { animation: spin .8s linear infinite; }
</style>
