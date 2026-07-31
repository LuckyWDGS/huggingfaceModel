export class PcmPlayer {
  private context: AudioContext | null = null
  private nextTime = 0
  private sources = new Set<AudioBufferSourceNode>()
  queuedSeconds = 0

  async unlock(): Promise<void> {
    this.context ??= new AudioContext()
    if (this.context.state === 'suspended') await this.context.resume()
  }

  async enqueue(pcm: Int16Array, sampleRate: number): Promise<void> {
    await this.unlock()
    const context = this.context!
    const buffer = context.createBuffer(1, pcm.length, sampleRate)
    const channel = buffer.getChannelData(0)
    for (let i = 0; i < pcm.length; i += 1) channel[i] = pcm[i] / 32768
    const source = context.createBufferSource()
    source.buffer = buffer
    source.connect(context.destination)
    const startAt = Math.max(context.currentTime + .025, this.nextTime)
    source.start(startAt)
    this.nextTime = startAt + buffer.duration
    this.queuedSeconds = Math.max(0, this.nextTime - context.currentTime)
    this.sources.add(source)
    source.onended = () => { this.sources.delete(source); this.queuedSeconds = Math.max(0, this.nextTime - context.currentTime) }
  }

  stop(): void {
    for (const source of this.sources) { try { source.stop() } catch { /* already stopped */ } }
    this.sources.clear()
    this.nextTime = this.context?.currentTime || 0
    this.queuedSeconds = 0
  }

  async close(): Promise<void> { this.stop(); await this.context?.close(); this.context = null }
}
