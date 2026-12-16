/**
 * Browser Web Audio API helper for full-duplex 16kHz PCM capture and 24kHz PCM playback.
 */

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

function downsampleTo16kPcm(input: Float32Array, inputRate: number): Uint8Array {
  const ratio = inputRate / 16000;
  const targetLen = Math.max(1, Math.round(input.length / ratio));
  const pcm = new Int16Array(targetLen);
  for (let i = 0; i < targetLen; i += 1) {
    const idx = Math.min(input.length - 1, Math.round(i * ratio));
    const clamped = Math.max(-1, Math.min(1, input[idx]));
    pcm[i] = clamped < 0 ? clamped * 32768 : clamped * 32767;
  }
  return new Uint8Array(pcm.buffer);
}

export class LiveAudioController {
  private audioCtx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private processor: ScriptProcessorNode | null = null;
  private nextPlayTime = 0;
  private activeSources: AudioBufferSourceNode[] = [];
  private muted = false;

  async startMic(onPcmChunkBase64: (b64: string) => void): Promise<void> {
    const AudioCtxCtor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    this.audioCtx = new AudioCtxCtor();
    this.nextPlayTime = this.audioCtx.currentTime;

    this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const source = this.audioCtx.createMediaStreamSource(this.stream);
    this.processor = this.audioCtx.createScriptProcessor(4096, 1, 1);
    this.processor.onaudioprocess = (event: AudioProcessingEvent) => {
      if (this.muted || !this.audioCtx) return;
      const samples = event.inputBuffer.getChannelData(0);
      const pcm = downsampleTo16kPcm(samples, this.audioCtx.sampleRate);
      onPcmChunkBase64(bytesToBase64(pcm));
    };
    source.connect(this.processor);
    this.processor.connect(this.audioCtx.destination);
  }

  playPcmChunk(b64: string, sampleRate = 24000): void {
    if (!this.audioCtx) {
      const AudioCtxCtor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.audioCtx = new AudioCtxCtor();
      this.nextPlayTime = this.audioCtx.currentTime;
    }
    const u8 = base64ToBytes(b64);
    const i16 = new Int16Array(u8.buffer, u8.byteOffset, Math.floor(u8.byteLength / 2));
    const f32 = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i += 1) {
      f32[i] = i16[i] / 32768;
    }
    const buffer = this.audioCtx.createBuffer(1, f32.length, sampleRate);
    buffer.getChannelData(0).set(f32);
    const node = this.audioCtx.createBufferSource();
    node.buffer = buffer;
    node.connect(this.audioCtx.destination);
    const startAt = Math.max(this.audioCtx.currentTime + 0.02, this.nextPlayTime);
    node.start(startAt);
    this.nextPlayTime = startAt + buffer.duration;
    this.activeSources.push(node);
    node.onended = () => {
      this.activeSources = this.activeSources.filter((s) => s !== node);
    };
  }

  interrupt(): void {
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch {
        // Ignore already stopped buffer source.
      }
    }
    this.activeSources = [];
    if (this.audioCtx) {
      this.nextPlayTime = this.audioCtx.currentTime;
    }
  }

  setMuted(muted: boolean): void {
    this.muted = muted;
  }

  stop(): void {
    this.interrupt();
    if (this.processor) {
      try {
        this.processor.disconnect();
      } catch {
        // Ignore cleanup errors.
      }
      this.processor = null;
    }
    if (this.stream) {
      for (const track of this.stream.getTracks()) {
        track.stop();
      }
      this.stream = null;
    }
    if (this.audioCtx) {
      void this.audioCtx.close();
      this.audioCtx = null;
    }
    this.muted = false;
  }
}
