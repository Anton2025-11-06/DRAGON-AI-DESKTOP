/**
 * 输入框内联资源标记（chip token）的唯一编解码处。
 *
 * 为什么需要：选中的资源过去挂在输入框上方一行独立 chips 里，删除键碰不到、也没法
 * 在资源前后写话。现在把资源写成文本里的一个标记 `⟦key⟧`，它随文字一起排布、可放在
 * 任意位置；编辑器把它渲染成原子标签，退格整块删除。
 *
 * 三条约束：
 * - 编码可逆：chips 的 key 可能含换行/制表符（附件路径等），转义后才能塞进文本再解回来；
 * - 未识别的 `⟦…⟧` 原样保留，用户手打的这类字符不会被吞；
 * - 纯函数、无 React/DOM 依赖，store 与视图共用。
 */

import type { ComposerChip } from '../api/client';

const OPEN = '⟦';
const CLOSE = '⟧';
const ESC = '⟄';
/** 反斜杠不是边界字符（Windows 路径里到处都是），原样留着；只处理空白与标记边界 */
const NEEDS_ESC = /[\s⟦⟧⟄]/g;
const ESC_MAP: Record<string, string> = {
  ' ': '·', '\t': '→', '\n': '⏎', '\r': '␍', [OPEN]: '❬', [CLOSE]: '❭', [ESC]: '▰',
};

/**
 * 标记字符 → 原文。fromEntries 会折叠掉「值与键相同」的空格与制表符两条，必须显式补回，
 * 否则 ⟄· / ⟄→ 解不回原字符。
 */
const UNESC_MAP: Record<string, string> = {
  ...Object.fromEntries(Object.entries(ESC_MAP).map(([ch, mark]) => [mark, ch])),
  ' ': ' ', '\t': '\t',
};

/**
 * key → 标记体：每个边界字符写成「⟄ + 标记字符」。
 * 不带 ⟄ 前缀解不回来——资源名里本来就常有「·」「→」这类字符（文件名、箭头），
 * 只有带前缀才能区分「这是转义」还是「这是原文」。
 */
export const escapeTokenKey = (key: string): string =>
  String(key || '').replace(NEEDS_ESC, (c) => `${ESC}${ESC_MAP[c] ?? c}`);

export function unescapeTokenKey(raw: string): string {
  // 先整串判断，避免每个字符都走一遍对象查找
  if (raw.indexOf(ESC) < 0 && raw.indexOf('▰') < 0) return raw;
  let out = '';
  for (let i = 0; i < raw.length; i += 1) {
    if (raw[i] === ESC && UNESC_MAP[raw[i + 1]] !== undefined) {
      out += UNESC_MAP[raw[i + 1]];
      i += 1;
      continue;
    }
    // 行尾裸转义符 / 未知组合：原样吐出 ⟄，不吞掉后面的字符
    out += raw[i];
  }
  return out;
}

/** 标记体 → key：没有转义符时直接返回原串（热路径，编辑器每次读取都会走） */
export function decodeTokenBody(body: string): string {
  return body.indexOf(ESC) < 0 ? body : unescapeTokenKey(body);
}

/** 一个资源在文本里占的那段标记 */
export const chipToken = (key: string): string => `${OPEN}${escapeTokenKey(key)}${CLOSE}`;

/** 文本里出现过的所有资源 key（按出现顺序，重复只留一次） */
export function extractChipKeys(text: string): string[] {
  const re = new RegExp(`${OPEN}([\\s\\S]*?)${CLOSE}`, 'g');
  const keys: string[] = [];
  let m = re.exec(text || '');
  while (m) {
    const key = unescapeTokenKey(m[1]);
    if (key && !keys.includes(key)) keys.push(key);
    m = re.exec(text || '');
  }
  return keys;
}

/** 从文本里摘掉某个资源的标记（面板取消勾选 / 点 × 时用） */
export function removeChipToken(text: string, key: string): string {
  const token = chipToken(key);
  return text.includes(token) ? text.split(token).join('') : text;
}

/** 去掉全部标记，得到纯自然语言（复制、语音追加等场景） */
export function stripChipTokens(text: string): string {
  return (text || '').replace(new RegExp(`${OPEN}[\\s\\S]*?${CLOSE}`, 'g'), '');
}

/** 文本里是否含资源标记 */
export const hasChipToken = (text: string): boolean =>
  new RegExp(`${OPEN}[\\s\\S]*?${CLOSE}`).test(text || '');

/**
 * 去掉文本末尾的 /xxx 或 @xxx 触发词，但保住 ⟦…⟧ 资源标记。
 * 触发面板后勾选资源，草稿会变成「@⟦kb::5⟧」这种样子：末尾是一串资源标记，
 * 触发符在它们前面。只有自然语言部分行尾的光杆触发词该清，标记连同正文原样留下；
 * 附件标记里的路径本身就带 /（⟦attachment:D:/a/b.png⟧），更不能按 / 截断。
 */
export function stripTrailingTrigger(text: string): string {
  const src = text || '';
  // 编辑器删空后可能残留占位换行（文本里是 \n）：行尾空白不参与触发词判断
  let end = src.length;
  while (end > 0 && /\s/.test(src[end - 1])) end -= 1;
  // 先把末尾连续的资源标记摘出来（标记体内不会出现未转义的 ⟧）
  const tailRe = new RegExp(`${OPEN}[^${CLOSE}]*${CLOSE}$`);
  let cut = end;
  for (;;) {
    const m = src.slice(0, cut).match(tailRe);
    if (!m) break;
    cut -= m[0].length;
  }
  const head = src.slice(0, cut);
  const cleaned = head.replace(/[/@][^\s@/]*$/, '');
  return cleaned === head ? src : cleaned + src.slice(cut);
}

/**
 * 「把资源插进输入框」的注册点。
 *
 * store 不能 import 视图层（ChatView → store → ChatView 会成环），所以由 ChatView
 * 挂载时把自己编辑器的插入函数登记到这里，其它入口（资源面板、附件上传）调 addChip
 * 就能走同一条路：既写 chips，又把标签插到光标处。
 */
type ChipMounter = (chip: ComposerChip) => void;
let chipMounter: ChipMounter | null = null;

export const registerChipMounter = (fn: ChipMounter | null) => { chipMounter = fn; };

/** 有没有编辑器在接活：ChatView 没挂载（用户在知识库/编排页）时为 false */
export const hasChipMounter = (): boolean => chipMounter !== null;

export function addChip(chip: ComposerChip): void {
  if (chipMounter) chipMounter(chip);
}

export interface ChipTokenPart {
  kind: 'text' | 'chip';
  text?: string;
  key?: string;
  chip?: ComposerChip;
  /** 有标记但当前会话已没有这个资源（如历史消息里的失效资源） */
  missing?: boolean;
}

/**
 * 按标记切段，供气泡渲染成「正文 + 小标签」。
 * known 传当前 chips 列表，用来还原名称与类型；查不到就标 missing，只显 key。
 */
export function splitChipTokens(text: string, known?: ComposerChip[]): ChipTokenPart[] {
  const src = text || '';
  const re = new RegExp(`${OPEN}([\\s\\S]*?)${CLOSE}`, 'g');
  const parts: ChipTokenPart[] = [];
  let last = 0;
  let m = re.exec(src);
  while (m) {
    if (m.index > last) parts.push({ kind: 'text', text: src.slice(last, m.index) });
    const key = unescapeTokenKey(m[1]);
    const chip = (known || []).find((c) => c.key === key);
    parts.push(chip ? { kind: 'chip', key, chip } : { kind: 'chip', key, missing: true });
    last = m.index + m[0].length;
    m = re.exec(src);
  }
  if (last < src.length) parts.push({ kind: 'text', text: src.slice(last) });
  return parts;
}

/** 导出 Markdown 等纯文本场合：标记换成可读的资源名 */
export function chipTokensToNames(text: string, known?: ComposerChip[]): string {
  return splitChipTokens(text, known)
    .map((p) => (p.kind === 'text' ? p.text! : `[${p.chip?.name || p.key}]`))
    .join('');
}
