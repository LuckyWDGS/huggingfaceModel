<script setup lang="ts">
import { onMounted, ref } from 'vue'
import AppShell, { type PageId } from '@/layouts/AppShell.vue'
import OverviewPage from '@/features/overview/OverviewPage.vue'
import VoiceLibraryPage from '@/features/voices/VoiceLibraryPage.vue'
import WorkbenchPage from '@/features/workbench/WorkbenchPage.vue'
import StreamingPage from '@/features/streaming/StreamingPage.vue'
import GuidePage from '@/features/guide/GuidePage.vue'
import { useServiceData } from '@/app/useServiceData'

const page = ref<PageId>('overview')
const service = useServiceData()
const endpoint = window.location.origin

function navigate(next: PageId): void {
  page.value = next
  window.scrollTo({ top: 0, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
}

onMounted(service.refresh)
</script>

<template>
  <AppShell :page="page" :online="service.online.value" :model-ready="Boolean(service.health.value?.ready)" :endpoint="endpoint" @navigate="navigate">
    <div v-if="service.error.value" class="error-banner" role="alert">
      <span class="status-dot bad" aria-hidden="true" />
      <span>{{ service.error.value }}</span>
      <button class="btn" type="button" @click="service.refresh">重新连接</button>
    </div>
    <Transition name="page" mode="out-in">
      <OverviewPage v-if="page === 'overview'" :health="service.health.value" :voices="service.voices.value" :loading="service.loading.value" @refresh="service.refresh" @navigate="navigate" />
      <VoiceLibraryPage v-else-if="page === 'voices'" :voices="service.voices.value" :loading="service.loading.value" @refresh="service.refresh" />
      <WorkbenchPage v-else-if="page === 'workbench'" :voices="service.voices.value" />
      <StreamingPage v-else-if="page === 'streaming'" :voices="service.voices.value" />
      <GuidePage v-else />
    </Transition>
  </AppShell>
</template>

<style scoped>
.error-banner .btn { margin-left: auto; min-height: 34px; }
.page-enter-active, .page-leave-active { transition: opacity .15s ease, transform .15s ease; }
.page-enter-from { opacity: 0; transform: translateY(3px); }
.page-leave-to { opacity: 0; }
</style>
