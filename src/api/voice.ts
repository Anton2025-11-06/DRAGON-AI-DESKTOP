/**
 * 桌面端语音输入：MediaRecorder 录一段 → 解成 16k 单声道 WAV → 交本地 sidecar 转写。
 *
 * 为什么不用 Web Speech API：Electron 内核里没有 Google 语音后端，
 * webkitSpeechRecognition 这个对象是在的、start() 也会回 onstart，紧跟着就是
 * onerror('network')（打包件 CDP 实测事件序列 start → error=network → end），
 * 用户看到的是「点了麦克风啥也没发生」。getUserMedia 反而是真能拿到轨道的，
 * 于是录音留在渲染层，转写交给 sidecar（core/asr.py）：先用已有模型的 key 打厂商
 * 公共 ASR 网关（零配置），再落本地 whisper。渲染层不需要知道用哪条路。
 *
 * 为什么自己封 WAV：各家 ASR 端点对 webm/opus 的支持不齐，wav 是唯一都能吃的那一个；
 * 顺手降到 16k 单声道，30 句话约 1MB，multipart 与 base64 内联两种形态都扛得住。
 * 解不出音频帧就退回原始字节让服务端再试一次——宁可多试一次，不要因为降级就没声。
 *
 * 耗时为什么分三段报：sidecar 只量得到它自己那一段（模型往返），而用户感觉到的延迟
 * 还包括「录音器收束 chunk」「解码重采样封 WAV」「 multipart 上行」。把这三段分开
 * 回给界面，才知道慢在哪一头——本地 whisper 是模型段大，代理/网络是上行段大。
 */
import { api } from './client';

/** 超过这个时长自动收尾： ASR 端点普遍对超长音频不友好，也避免用户忘了点停 */
export const MAX_VOICE_MS = 120000;

/** 一次转写的产出 + 分段的耗时（都是墙上时钟，可以直接相加比对） */
export interface VoiceResult {
  text: string;
  /** sidecar 内部计时：拼候选 + 打厂商/本地引擎那一段 */
  ms: number;
  /** rec.stop() → onstop 拿到完整 blob */
  takeMs: number;
  /** 解码 + 降采样 + 封 WAV（AudioContext 在渲染层跑） */
  decodeMs: number;
  /** 发请求到拿回执的整段往返（含 sidecar 里的 ms） */
  roundMs: number;
  /** 上行开销 = roundMs - ms：multipart 编码、网络、sidecar 读体 */
  netMs: number;
  /** 点结束到文本上屏的全程，用户实际感受的那个数 */
  totalMs: number;
  /** 录了多久 */
  voiceMs: number;
  /** 送出去的音频字节数 */
  bytes: number;
  modelName: string;
  model: string;
  engine: string;
}

/** 00:07 这样的秒表文本 */
export function fmtElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

/** 毫秒翻成 1 位小数的秒 */
export function fmtSec(ms: number): string {
  return (Math.max(0, ms) / 1000).toFixed(1);
}

/**
 * 转写完成后的那句人话：型号 + 全程 + 分段。
 * 分段留两段就够（模型 vs 其余），四个数摊开反而读不完一条 toast。
 */
export function describeVoiceResult(r: VoiceResult): string {
  const who = r.model || r.modelName || '转写引擎';
  const via = r.engine === 'local' ? '本地 whisper' : `远程 ${who}`;
  const other = Math.max(0, r.totalMs - r.ms);
  return `已转写（${via}）全程 ${fmtSec(r.totalMs)}s：模型 ${fmtSec(r.ms)}s + 解码上行 ${fmtSec(other)}s`;
}

const ERROR_TEXT: Record<string, string> = {
  // navigator.mediaDevices.getUserMedia 抛的 DOMException
  NotAllowedError: '麦克风权限被拒绝：到 Windows「设置 › 隐私和安全性 › 麦克风」里允许本机应用访问，重开 DRAGON-AI 后再试',
  PermissionDeniedError: '麦克风权限被拒绝：请在系统设置里允许 DRAGON-AI 使用麦克风',
  NotFoundError: '没有检测到麦克风设备：接一个麦克风，或在系统声音设置里启用输入设备',
  DevicesNotFoundError: '没有检测到麦克风设备：接一个麦克风后再试',
  NotReadableError: '麦克风取不到数据：多半正被会议/录屏等应用占用，关掉它再试',
  TrackStartError: '麦克风启动失败：设备可能被占用或已拔出',
  OverconstrainedError: '当前麦克风不满足采集参数：换一个输入设备再试',
  SecurityError: '安全策略拦住了麦克风：语音输入只在桌面端窗口内可用',
  AbortError: '录音被中断：再点一次麦克风重试',
  // 兼容旧的 SpeechRecognition 错误码（真跑到那条路时也能说清）
  notallowed: '麦克风权限被拒绝：请在系统设置里允许 DRAGON-AI 使用麦克风',
  'service-not-allowed': '系统语音服务不可用：请确认已保存至少一条带 API Key 的模型，或装本地语音引擎',
  'no-speech': '没听到声音：点麦克风后稍等一秒再说话',
  'audio-capture': '没有可用的麦克风：请检查系统输入设备',
  network: '系统语音服务不可达（Electron 不带该后端）：已改走本地/厂商 ASR，若无转写结果请在「模型配置 → 语音输入」检查',
};

/** 把各种失败原因翻成人话 + 下一步动作；识别不出来的保留原文，别吞掉线索。 */
export function describeVoiceError(e: any): string {
  if (!e) return '录音失败：未知原因';
  const code = typeof e === 'string' ? e : (e.name || e.error || e.code || '');
  if (ERROR_TEXT[code]) return ERROR_TEXT[code];
  const msg = typeof e === 'string' ? e : String(e.message || e);
  return msg ? `语音输入失败：${msg.slice(0, 160)}` : '语音输入失败：未知原因';
}

function pickMime(): string {
  const MR = (window as any).MediaRecorder;
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'];
  if (MR && typeof MR.isTypeSupported === 'function') {
    return candidates.find((c) => MR.isTypeSupported(c)) || '';
  }
  return '';
}

function nameForMime(mime: string): string {
  if (mime.includes('ogg')) return 'voice.ogg';
  if (mime.includes('mp4')) return 'voice.m4a';
  if (mime.includes('wav')) return 'voice.wav';
  return 'voice.webm';
}

function downmixResample(buf: AudioBuffer, rate: number): Float32Array {
  const channels = Math.max(1, buf.numberOfChannels);
  const n = buf.length;
  const mix = new Float32Array(n);
  for (let c = 0; c < channels; c++) {
    const data = buf.getChannelData(c);
    for (let i = 0; i < n; i++) mix[i] += data[i] / channels;
  }
  const outN = Math.max(1, Math.round((n * rate) / (buf.sampleRate || rate)));
  if (outN === n && buf.sampleRate === rate) return mix;
  const out = new Float32Array(outN);
  const step = n > 1 ? (n - 1) / (outN - 1) : 1;
  for (let i = 0; i < outN; i++) {
    const pos = i * step;
    const i0 = Math.floor(pos);
    const i1 = Math.min(n - 1, i0 + 1);
    const frac = pos - i0;
    out[i] = mix[i0] * (1 - frac) + mix[i1] * frac;
  }
  return out;
}

function encodeWav(samples: Float32Array, rate: number): ArrayBuffer {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const tag = (off: number, s: string) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  tag(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  tag(8, 'WAVE');
  tag(12, 'fmt ');
  view.setUint32(16, 16, true);   // PCM chunk 长度
  view.setUint16(20, 1, true);    // 1 = 未压缩 PCM
  view.setUint16(22, 1, true);    // 单声道
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);  // byteRate = 采样率 × 声道 × 2 字节
  view.setUint16(32, 2, true);    // blockAlign
  view.setUint16(34, 16, true);   // 位深
  tag(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  let off = 44;
  for (let i = 0; i < samples.length; i++) {
    const v = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(off, v < 0 ? v * 0x8000 : v * 0x7fff, true);
    off += 2;
  }
  return view.buffer;
}

/** 录到的音 → 可转写的字节；解码失败时原样退回，不在这一步判死。 */
async function toWav(blob: Blob): Promise<{ blob: Blob; name: string }> {
  const AC = (window as any).AudioContext || (window as any).webkitAudioContext;
  const fallback = { blob, name: nameForMime(blob.type) };
  if (!AC || !blob.size) return fallback;
  let buf: ArrayBuffer;
  try {
    buf = await blob.arrayBuffer();
  } catch {
    return fallback;
  }
  let audio: AudioBuffer;
  const ctx = new AC();
  try {
    audio = await ctx.decodeAudioData(buf.slice(0));
  } catch {
    void (ctx as any).close?.();
    return fallback;
  }
  void (ctx as any).close?.();   // 每次录音留一个 AudioContext 会慢慢吃满内核配额
  const samples = downmixResample(audio, 16000);
  if (!samples.length) return fallback;
  return { blob: new Blob([encodeWav(samples, 16000)], { type: 'audio/wav' }), name: 'voice.wav' };
}

/**
 * 一次录音的生命周期：start() → stop() 拿回转写文本。
 * stop()/cancel() 都会放掉麦克风轨道——留着不让别的应用用是失礼的。
 */
export class VoiceRecorder {
  private stream: MediaStream | null = null;
  private rec: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private startedAt = 0;

  static supported(): boolean {
    return typeof navigator !== 'undefined'
      && !!navigator.mediaDevices?.getUserMedia
      && typeof (window as any).MediaRecorder !== 'undefined';
  }

  get recording(): boolean { return !!this.rec; }

  elapsed(): number { return this.startedAt ? Date.now() - this.startedAt : 0; }

  async start(): Promise<void> {
    if (this.rec) return;
    if (!VoiceRecorder.supported()) {
      throw new Error('当前环境没有录音能力（缺 getUserMedia 或 MediaRecorder），可改用系统输入法的语音转写');
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
    } catch (e) {
      throw new Error(describeVoiceError(e));
    }
    const mime = pickMime();
    let rec: MediaRecorder;
    try {
      rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    } catch (e) {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error(`创建录音器失败：${describeVoiceError(e)}`);
    }
    this.chunks = [];
    rec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) this.chunks.push(ev.data); };
    try {
      rec.start();
    } catch (e) {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error(`开始录音失败：${describeVoiceError(e)}`);
    }
    this.stream = stream;
    this.rec = rec;
    this.startedAt = Date.now();
  }

  private release(): void {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.rec = null;
    this.startedAt = 0;
  }

  /** 只丢录音，不转写（切会话、组件卸载时用）。 */
  cancel(): void {
    const rec = this.rec;
    this.chunks = [];
    try { if (rec && rec.state !== 'inactive') rec.stop(); } catch { /* 已经停了 */ }
    this.release();
  }

  /** 转写一段录音：返回文本 + 实际走的那条通道（remote/local）与型号名 + 分段耗时。 */
  async stop(): Promise<VoiceResult> {
    const rec = this.rec;
    if (!rec) throw new Error('现在没有在录音');
    const voiceMs = this.elapsed();
    const t0 = performance.now();
    const blob = await new Promise<Blob>((resolve, reject) => {
      rec.onstop = () => resolve(new Blob(this.chunks, { type: rec.mimeType || 'audio/webm' }));
      rec.onerror = (e: any) => reject(new Error(describeVoiceError(e?.error || e)));
      try { rec.stop(); } catch (e) { reject(new Error(describeVoiceError(e))); }
    }).finally(() => this.release());
    const tTake = performance.now();

    if (!blob.size) throw new Error('录到的是空音频：点一下麦克风，说完再点一下结束');
    const wav = await toWav(blob);
    const tWav = performance.now();
    const res = await api.transcribeAudio(wav.blob, wav.name);
    const tEnd = performance.now();
    const roundMs = Math.round(tEnd - tWav);
    const engineMs = Number(res?.ms) || 0;
    return {
      text: (res?.text || '').trim(),
      ms: engineMs,
      takeMs: Math.round(tTake - t0),
      decodeMs: Math.round(tWav - tTake),
      roundMs,
      // 上行那一段单独给出来：本地 sidecar 走 127.0.0.1 时这里只有几毫秒，
      // 一旦它很大，问题在网络或代理，不在 ASR 模型
      netMs: Math.max(0, roundMs - engineMs),
      totalMs: Math.round(tEnd - t0),
      voiceMs,
      bytes: wav.blob.size,
      modelName: res?.modelName || res?.model || '',
      model: res?.model || '',
      engine: res?.engine || '',
    };
  }
}
