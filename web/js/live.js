// CareVaani Live client: mic (PCM16 16 kHz) -> server WebSocket -> Gemini Live; plays PCM16 24 kHz replies.
const WORKLET = `
class PcmCapture extends AudioWorkletProcessor {
  process(inputs) { const ch = inputs[0] && inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
}
registerProcessor('pcm-capture', PcmCapture);`;

export class LiveClient {
  constructor({ mode = 'attendant', patientId = null, note = false, on = () => {} }) {
    this.mode = mode; this.patientId = patientId; this.note = note; this.on = on;
    this.ws = null; this.micCtx = null; this.stream = null; this.playCtx = null;
    this.nextTime = 0; this.sources = new Set(); this.pending = new Float32Array(0);
    this.speaking = false; this.closed = false;
  }

  url() {
    const p = new URLSearchParams({ mode: this.mode, note: this.note ? '1' : '0' });
    if (this.patientId) p.set('patient_id', this.patientId);
    return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/live?${p}`;
  }

  async connect() {
    this.playCtx = new AudioContext({ sampleRate: 24000 });
    await this.playCtx.resume();
    this.ws = new WebSocket(this.url());
    this.ws.binaryType = 'arraybuffer';
    await new Promise((res, rej) => {
      this.ws.onopen = res; this.ws.onerror = () => rej(new Error('Could not reach CareVaani server'));
    });
    this.ws.onmessage = (ev) => {
      if (typeof ev.data !== 'string') return this.play(ev.data);
      const msg = JSON.parse(ev.data);
      if (msg.type === 'interrupted') this.stopPlayback();
      this.on(msg);
    };
    this.ws.onclose = () => { if (!this.closed) this.on({ type: 'closed' }); this.cleanup(); };
    await new Promise((res) => { const prev = this.on; this.on = (m) => { prev(m); if (m.type === 'ready' || m.type === 'error') { this.on = prev; res(); } }; });
  }

  async startMic() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    this.micCtx = new AudioContext({ sampleRate: 16000 });
    await this.micCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' })));
    const src = this.micCtx.createMediaStreamSource(this.stream);
    const node = new AudioWorkletNode(this.micCtx, 'pcm-capture');
    const mute = this.micCtx.createGain(); mute.gain.value = 0;
    src.connect(node); node.connect(mute); mute.connect(this.micCtx.destination);
    node.port.onmessage = (e) => this.pushMic(e.data);
  }

  pushMic(f32) {
    const merged = new Float32Array(this.pending.length + f32.length);
    merged.set(this.pending); merged.set(f32, this.pending.length);
    this.pending = merged;
    let level = 0; for (let i = 0; i < f32.length; i++) level = Math.max(level, Math.abs(f32[i]));
    this.on({ type: 'mic_level', level });
    while (this.pending.length >= 1600) {            // 100 ms frames
      const frame = this.pending.subarray(0, 1600);
      this.pending = this.pending.slice(1600);
      const pcm = new Int16Array(frame.length);
      for (let i = 0; i < frame.length; i++) pcm[i] = Math.max(-1, Math.min(1, frame[i])) * 0x7fff;
      if (this.ws?.readyState === 1) this.ws.send(pcm.buffer);
    }
  }

  // Stream a pre-recorded PCM16 16 kHz voice note as if it were spoken live (judges without a mic / demo video).
  async streamSample(pcmUrl, mp3Url) {
    const buf = await (await fetch(pcmUrl)).arrayBuffer();
    if (mp3Url) { this.sampleAudio = new Audio(mp3Url); this.sampleAudio.play().catch(() => {}); }
    const bytes = new Uint8Array(buf);
    for (let i = 0; i < bytes.length && this.ws?.readyState === 1; i += 3200) {
      this.ws.send(bytes.slice(i, i + 3200).buffer);
      const chunk = new Int16Array(bytes.slice(i, i + 3200).buffer);
      let level = 0; for (let j = 0; j < chunk.length; j += 8) level = Math.max(level, Math.abs(chunk[j]) / 32768);
      this.on({ type: 'mic_level', level });
      await new Promise((r) => setTimeout(r, 100));
    }
    const silence = new Int16Array(16000);           // 1 s of silence so voice activity detection closes the turn
    if (this.ws?.readyState === 1) { this.ws.send(silence.buffer); this.ws.send(JSON.stringify({ type: 'audio_end' })); }
  }

  sendText(text) { if (this.ws?.readyState === 1) this.ws.send(JSON.stringify({ type: 'text', text })); }

  play(arrayBuf) {
    const i16 = new Int16Array(arrayBuf);
    const f32 = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
    const ab = this.playCtx.createBuffer(1, f32.length, 24000);
    ab.copyToChannel(f32, 0);
    const s = this.playCtx.createBufferSource();
    s.buffer = ab; s.connect(this.playCtx.destination);
    const t = Math.max(this.playCtx.currentTime + 0.03, this.nextTime);
    s.start(t); this.nextTime = t + ab.duration;
    this.sources.add(s);
    if (!this.speaking) { this.speaking = true; this.on({ type: 'speaking', on: true }); }
    s.onended = () => {
      this.sources.delete(s);
      if (this.sources.size === 0) { this.speaking = false; this.on({ type: 'speaking', on: false }); }
    };
  }

  stopPlayback() {
    for (const s of this.sources) { try { s.stop(); } catch {} }
    this.sources.clear(); this.nextTime = 0;
    if (this.speaking) { this.speaking = false; this.on({ type: 'speaking', on: false }); }
  }

  cleanup() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.micCtx?.close().catch(() => {}); this.micCtx = null;
    this.sampleAudio?.pause();
  }

  close() {
    this.closed = true;
    try { this.ws?.send(JSON.stringify({ type: 'close' })); } catch {}
    this.ws?.close(); this.stopPlayback(); this.cleanup();
    setTimeout(() => this.playCtx?.close().catch(() => {}), 300);
  }
}

// ---------- shared UI helpers ----------
export const LANG = { te: 'Telugu', hi: 'Hindi', ta: 'Tamil', kn: 'Kannada', en: 'English' };
export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
export const timeAgo = (iso) => {
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return 'just now'; if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`; return `${Math.floor(d / 86400)} d ago`;
};
export const clock = (iso) => new Date(iso).toLocaleString('en-IN', { hour: 'numeric', minute: '2-digit', day: 'numeric', month: 'short' });
export function vitalsChips(v = {}) {
  const c = [];
  if (v.bp_systolic) c.push(`BP ${v.bp_systolic}/${v.bp_diastolic ?? '?'}`);
  if (v.sugar_mg_dl) c.push(`Sugar ${v.sugar_mg_dl}${v.sugar_type ? ' ' + v.sugar_type : ''}`);
  if (v.temperature_f) c.push(`Temp ${v.temperature_f}°F`);
  if (v.pulse) c.push(`Pulse ${v.pulse}`);
  if (v.spo2) c.push(`SpO₂ ${v.spo2}%`);
  return c.map((x) => `<span class="chip">${esc(x)}</span>`).join('');
}
export function flagList(flags = []) {
  if (!flags.length) return '<div class="muted">No concerns found against the care plan.</div>';
  return flags.map((f) => `<div class="flag ${esc(f.severity)}"><div class="flag-title"><span class="dot"></span>${esc(f.title)}</div>
    <div class="flag-ev">${esc(f.evidence)}</div><div class="flag-act">→ ${esc(f.suggested_action)}</div></div>`).join('');
}
