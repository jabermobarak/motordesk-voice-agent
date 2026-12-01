class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(320);
    this.index = 0;
  }
  process(inputs) {
    for (const sample of inputs[0]?.[0] || []) {
      this.frame[this.index++] = Math.round(
        Math.max(-1, Math.min(1, sample)) * 32767,
      );
      if (this.index === 320) {
        this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new Int16Array(320);
        this.index = 0;
      }
    }
    return true;
  }
}
registerProcessor("capture", Capture);
