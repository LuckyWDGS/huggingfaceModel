<script setup lang="ts">
import { BookOpen, Home, Library, RadioTower, Volume2, Waves } from '@lucide/vue'
import type { Component } from 'vue'

export type PageId = 'overview' | 'voices' | 'workbench' | 'streaming' | 'guide'
defineProps<{ page: PageId; online: boolean; modelReady: boolean; endpoint: string }>()
defineEmits<{ navigate: [page: PageId] }>()

const items: Array<{ id: PageId; label: string; icon: Component }> = [
  { id: 'overview', label: '概览', icon: Home },
  { id: 'voices', label: '声音库', icon: Library },
  { id: 'workbench', label: 'TTS 工作台', icon: Waves },
  { id: 'streaming', label: '流式调试', icon: RadioTower },
  { id: 'guide', label: '接口指南', icon: BookOpen },
]
</script>

<template>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand-mark" aria-hidden="true"><Volume2 :size="25" /></div>
      <nav aria-label="主导航">
        <button v-for="item in items" :key="item.id" :class="['nav-item', { active: page === item.id }]" type="button" @click="$emit('navigate', item.id)">
          <component :is="item.icon" :size="20" aria-hidden="true" /><span>{{ item.label }}</span>
        </button>
      </nav>
      <p class="side-note">Qwen3-TTS<br />本地控制台</p>
    </aside>

    <header class="topbar">
      <div class="mobile-logo"><Volume2 :size="24" aria-hidden="true" /></div>
      <strong>Qwen TTS 控制台</strong>
      <div class="service-state" :title="modelReady ? '模型已就绪' : '模型尚未就绪'">
        <span :class="['status-dot', { ok: online && modelReady, bad: !online }]" />
        <span>{{ !online ? '服务离线' : modelReady ? '服务运行中' : '模型准备中' }}</span>
      </div>
      <span class="endpoint">连接地址：{{ endpoint }}</span>
    </header>

    <main class="content"><slot /></main>

    <nav class="bottom-nav" aria-label="移动端主导航">
      <button v-for="item in items" :key="item.id" :class="{ active: page === item.id }" type="button" @click="$emit('navigate', item.id)">
        <component :is="item.icon" :size="21" aria-hidden="true" /><span>{{ item.label.replace('TTS ', '') }}</span>
      </button>
    </nav>
  </div>
</template>

<style scoped>
.shell { min-height: 100vh; display: grid; grid-template-columns: var(--sidebar) 1fr; grid-template-rows: 62px 1fr; }
.sidebar { position: fixed; inset: 0 auto 0 0; z-index: 30; width: var(--sidebar); display: flex; flex-direction: column; color: white; background: var(--nav); }
.brand-mark { height: 62px; display: grid; place-items: center; border-bottom: 1px solid rgb(255 255 255 / 6%); }
nav { padding: 12px 8px; }
.nav-item { width: 100%; height: 47px; display: flex; align-items: center; gap: 12px; border: 0; border-radius: 5px; padding: 0 18px; color: #e2e8ef; background: transparent; text-align: left; }
.nav-item:hover { background: rgb(255 255 255 / 7%); }
.nav-item.active { color: white; background: #174b87; box-shadow: inset 3px 0 var(--accent); }
.side-note { margin: auto 24px 24px; padding-top: 18px; border-top: 1px solid rgb(255 255 255 / 10%); color: var(--nav-muted); font-size: 12px; line-height: 1.7; }
.topbar { grid-column: 2; height: 62px; position: sticky; top: 0; z-index: 25; display: flex; align-items: center; gap: 20px; padding: 0 24px 0 28px; border-bottom: 1px solid var(--border); background: rgb(255 255 255 / 96%); }
.topbar strong { font-size: 18px; }
.service-state { margin-left: auto; display: flex; align-items: center; gap: 8px; }
.endpoint { color: var(--muted); padding-left: 20px; border-left: 1px solid var(--border); font-size: 13px; }
.mobile-logo, .bottom-nav { display: none; }
.content { grid-column: 2; min-width: 0; padding: 16px; }
@media (max-width: 760px) {
  .shell { display: block; padding: 61px 0 70px; }
  .sidebar { display: none; }
  .topbar { position: fixed; inset: 0 0 auto; height: 61px; padding: 0 16px; }
  .mobile-logo { display: flex; }
  .topbar strong { font-size: 17px; }
  .endpoint { display: none; }
  .service-state { font-size: 12px; margin-left: auto; }
  .content { padding: 12px; }
  .bottom-nav { position: fixed; inset: auto 0 0; z-index: 30; height: 66px; display: grid; grid-template-columns: repeat(5, 1fr); padding: 4px 2px calc(4px + env(safe-area-inset-bottom)); border-top: 1px solid var(--border); background: white; }
  .bottom-nav button { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px; min-width: 0; border: 0; color: var(--muted); background: transparent; font-size: 11px; }
  .bottom-nav button.active { color: var(--accent); }
}
</style>
