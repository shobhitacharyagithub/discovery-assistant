// Turns 2 input channels (0 = your mic, 1 = Meet tab) into interleaved 16-bit PCM chunks of ~100 ms.
class PcmWriter extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frames = 1600; // 100 ms at 16 kHz
    this.buf = new Int16Array(this.frames * 2);
    this.n = 0;
  }
  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;
    const a = input[0], b = input[1] || input[0];
    for (let i = 0; i < a.length; i++) {
      const s0 = Math.max(-1, Math.min(1, a[i])), s1 = Math.max(-1, Math.min(1, b[i]));
      this.buf[this.n * 2] = s0 < 0 ? s0 * 0x8000 : s0 * 0x7fff;
      this.buf[this.n * 2 + 1] = s1 < 0 ? s1 * 0x8000 : s1 * 0x7fff;
      this.n++;
      if (this.n === this.frames) {
        this.port.postMessage(this.buf.buffer.slice(0));
        this.n = 0;
      }
    }
    return true;
  }
}
registerProcessor('pcm-writer', PcmWriter);
