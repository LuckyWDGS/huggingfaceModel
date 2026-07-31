import { onBeforeUnmount, ref } from 'vue'

export function useAudioResult() {
  const audioUrl = ref('')
  const playing = ref(false)
  let audio: HTMLAudioElement | null = null

  function clear(): void {
    audio?.pause()
    audio = null
    playing.value = false
    if (audioUrl.value) URL.revokeObjectURL(audioUrl.value)
    audioUrl.value = ''
  }

  function setBlob(blob: Blob): void {
    clear()
    audioUrl.value = URL.createObjectURL(blob)
    audio = new Audio(audioUrl.value)
    audio.addEventListener('play', () => { playing.value = true })
    audio.addEventListener('pause', () => { playing.value = false })
    audio.addEventListener('ended', () => { playing.value = false })
  }

  async function toggle(): Promise<void> {
    if (!audio) return
    if (audio.paused) await audio.play()
    else audio.pause()
  }

  onBeforeUnmount(clear)
  return { audioUrl, playing, setBlob, toggle, clear }
}
