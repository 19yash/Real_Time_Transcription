// Runs on the audio thread. Converts mic audio (usually 44.1/48 kHz float)
// into 16 kHz, 16-bit little-endian mono PCM, posted in ~100 ms chunks.
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 1600; // 100 ms at 16 kHz

class PcmDownsampler extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE; // `sampleRate` is a worklet global
    this.pos = 0; // fractional read position into the incoming stream
    this.acc = 0;
    this.accCount = 0;
    this.out = new Int16Array(CHUNK_SAMPLES);
    this.outLen = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const ch = input[0];
    for (let i = 0; i < ch.length; i++) {
      // simple box-filter average over each output sample window
      this.acc += ch[i];
      this.accCount++;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        let s = this.acc / this.accCount;
        this.acc = 0;
        this.accCount = 0;
        s = Math.max(-1, Math.min(1, s));
        this.out[this.outLen++] = s < 0 ? s * 0x8000 : s * 0x7fff;
        if (this.outLen === CHUNK_SAMPLES) {
          // level for the UI meter
          let peak = 0;
          for (let j = 0; j < CHUNK_SAMPLES; j++) peak = Math.max(peak, Math.abs(this.out[j]));
          this.port.postMessage({ pcm: this.out.buffer, level: peak / 0x7fff }, [this.out.buffer]);
          this.out = new Int16Array(CHUNK_SAMPLES);
          this.outLen = 0;
        }
      }
    }
    return true;
  }
}

registerProcessor("pcm-downsampler", PcmDownsampler);
