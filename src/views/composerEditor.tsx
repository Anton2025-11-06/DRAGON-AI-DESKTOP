import { Bot, Blocks, BookOpen, Plug, Wrench, Paperclip, X } from 'lucide-react';
import { createRoot, type Root } from 'react-dom/client';
import type { ComposerChip } from '../api/client';
import { chipToken, decodeTokenBody, extractChipKeys } from '../store/chipTokens';
import { useAppStore } from '../store/useAppStore';

/** 资源类型 → 图标，与输入框、气泡两处共用一份口径 */
export const CHIP_ICONS: Record<string, any> = {
  agent: Bot, kb: BookOpen, mcp: Plug, skill: Blocks, tool: Wrench, attachment: Paperclip,
};

const TOKEN_RE = /⟦([\s\S]*?)⟧/g;
/** 标签两侧各留一个零宽空格：没有它，相邻两个原子标签会被当成同一字簇，退格一次删两个 */
const ZWSP = '\u200B';
const ZWSP_RE = new RegExp(ZWSP, 'g');

interface NodeOpts {
  /** 编辑器内可点 × 删除；气泡里只展示 */
  removable?: boolean;
  onRemove?: (key: string) => void;
}

function makeChipEl(key: string, name: string, source: string, opts: NodeOpts): HTMLElement {
  const el = document.createElement('span');
  el.className = `inline-chip${opts.removable ? ' removable' : ''}`;
  el.contentEditable = 'false';
  el.dataset.chipKey = key;
  const icon = document.createElement('span');
  icon.className = 'inline-chip-icon';
  const label = document.createElement('span');
  label.className = 'inline-chip-name';
  label.textContent = name || key;
  el.appendChild(icon);
  el.appendChild(label);
  if (name && name !== key) el.title = key;
  if (opts.removable) {
    const x = document.createElement('button');
    x.type = 'button';
    x.className = 'inline-chip-x';
    x.title = '移除该资源';
    const xIcon = document.createElement('span');
    xIcon.className = 'inline-chip-icon';
    x.appendChild(xIcon);
    // contenteditable=false 的子树里 click 不一定冒泡得出，用 mousedown + preventDefault
    // 既保证删掉，又不会让编辑器先失焦
    x.onmousedown = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      opts.onRemove?.(key);
    };
    el.appendChild(x);
    const roots: Root[] = [];
    roots.push(createRoot(icon));
    roots.push(createRoot(xIcon));
    (el as any).__chipRoots = roots;
  } else {
    const roots: Root[] = [createRoot(icon)];
    (el as any).__chipRoots = roots;
  }
  const roots = (el as any).__chipRoots as Root[];
  const Icon = CHIP_ICONS[source] || Paperclip;
  roots[0].render(<Icon size={11} />);
  if (roots[1]) roots[1].render(<X size={10} />);
  return el;
}

/** 卸载标签里的 React 根，避免反复重建 DOM 时留下孤儿 root */
export function disposeChipNodes(root: HTMLElement | null): void {
  if (!root) return;
  root.querySelectorAll<HTMLElement>('[data-chip-key]').forEach((el) => {
    const roots = (el as any).__chipRoots as Root[] | undefined;
    roots?.forEach((r) => { try { r.unmount(); } catch { /* 已卸载 */ } });
    delete (el as any).__chipRoots;
  });
}

function textNodeWithZwsp(s: string): Text {
  return document.createTextNode(ZWSP + s + ZWSP);
}

/**
 * 把「文本 + ⟦key⟧ 标记」铺进容器：文本成段，标记换成不可编辑的原子标签。
 * 只在结构真的变了时才重建，否则打字时光标会被 rebuild 抹掉。
 */
function renderInto(el: HTMLElement, value: string, chipsByKey: Map<string, ComposerChip>, opts: NodeOpts) {
  disposeChipNodes(el);
  el.textContent = '';
  let last = 0;
  TOKEN_RE.lastIndex = 0;
  let m = TOKEN_RE.exec(value);
  while (m) {
    const plain = value.slice(last, m.index);
    if (plain) el.appendChild(textNodeWithZwsp(plain));
    const key = decodeTokenBody(m[1]);
    const chip = chipsByKey.get(key);
    el.appendChild(makeChipEl(key, chip?.name || key, chip?.source || 'attachment', opts));
    last = m.index + m[0].length;
    m = TOKEN_RE.exec(value);
  }
  const tail = value.slice(last);
  if (tail) el.appendChild(textNodeWithZwsp(tail));
  if (!el.childNodes.length) el.appendChild(document.createTextNode(''));
}

function structureMatches(el: HTMLElement, value: string, keys: string[]): boolean {
  const texts: string[] = [];
  const nodeKeys: string[] = [];
  el.childNodes.forEach((n) => {
    if (n.nodeType === 3) texts.push((n.textContent || '').replace(new RegExp(ZWSP, 'g'), ''));
    else if (n instanceof HTMLElement && n.dataset.chipKey) nodeKeys.push(n.dataset.chipKey);
    else texts.push((n.textContent || '').replace(new RegExp(ZWSP, 'g'), ''));
  });
  if (nodeKeys.join('\u0001') !== keys.join('\u0001')) return false;
  return texts.join('') === value.replace(TOKEN_RE, '');
}

/** 外部草稿变化（切会话、编辑重发、清空）后同步编辑器内容；自己打字回来时结构一致，不动 DOM */
export function syncEditorText(el: HTMLElement, value: string, chips: ComposerChip[], opts: NodeOpts) {
  const keys = extractChipKeys(value);
  if (structureMatches(el, value, keys)) return;
  const byKey = new Map(chips.map((c) => [c.key, c]));
  for (const k of keys) if (!byKey.has(k)) byKey.set(k, { key: k, name: k, source: 'attachment' });
  renderInto(el, value, byKey, opts);
}

/** 编辑器 DOM → 「文本 + 标记」，退格删掉标签后文本自然少一段 */
export function readEditorText(el: HTMLElement): string {
  let out = '';
  const walk = (node: Node, block: boolean) => {
    if (node.nodeType === 3) { out += (node.textContent || '').replace(ZWSP_RE, ''); return; }
    if (node instanceof HTMLBRElement) { out += '\n'; return; }
    if (!(node instanceof HTMLElement)) return;
    // 原子标签：认得出来就直接写回标记，不必管它被包在第几层
    if (node.dataset.chipKey) { out += chipToken(node.dataset.chipKey); return; }
    // contenteditable 换行时会造出 div/p，块级边界补一个换行，两段话不粘在一起
    const isBlock = /^(DIV|P|LI|BLOCKQUOTE)$/.test(node.tagName);
    if (isBlock && block && out && !out.endsWith('\n')) out += '\n';
    node.childNodes.forEach((c) => walk(c, isBlock || block));
  };
  el.childNodes.forEach((n) => walk(n, false));
  return out;
}

/** 光标落在标签边缘时整块跳过，方向键不会钻进标签内部 */
export function normalizeCaret(el: HTMLElement): void {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) return;
  const range = sel.getRangeAt(0);
  if (!range.collapsed) return;
  const parent: Node = range.startContainer;
  if (parent.nodeType === 3 && parent.parentNode === el) {
    const off = range.startOffset;
    const data = parent.textContent || '';
    const atStart = off === 0 && prevChip(parent) !== null;
    const atEnd = off === data.length && nextChip(parent) !== null;
    const dir = atStart ? -1 : atEnd ? 1 : 0;
    if (dir !== 0) moveAcrossChips(el, parent, dir);
    return;
  }
  if (parent !== el) return;
  const kids = Array.from(el.childNodes);
  const i = Math.min(range.startOffset, kids.length - 1);
  const cur = kids[i];
  if (!(cur instanceof HTMLElement && cur.dataset.chipKey)) return;
  const r = document.createRange();
  const after = cur.nextSibling;
  if (after && after.nodeType === 3) r.setStart(after, 0);
  else if (after) r.setStartAfter(after);
  else r.selectNodeContents(el), r.collapse(false);
  r.collapse(true);
  sel.removeAllRanges();
  sel.addRange(r);
}

function prevChip(node: Node): HTMLElement | null {
  const p = node.previousSibling;
  return p instanceof HTMLElement && p.dataset.chipKey ? p : null;
}

function nextChip(node: Node): HTMLElement | null {
  const n = node.nextSibling;
  return n instanceof HTMLElement && n.dataset.chipKey ? n : null;
}

/** 从文本节点边界跨过一个或多个连续标签 */
function moveAcrossChips(el: HTMLElement, node: Node, dir: 1 | -1): void {
  let sib: Node | null = dir > 0 ? node.nextSibling : node.previousSibling;
  while (sib instanceof HTMLElement && sib.dataset.chipKey) {
    const next = dir > 0 ? sib.nextSibling : sib.previousSibling;
    if (!(next instanceof HTMLElement && next.dataset.chipKey)) break;
    sib = next;
  }
  if (!(sib instanceof HTMLElement && sib.dataset.chipKey)) return;
  const sel = window.getSelection();
  if (!sel) return;
  const r = document.createRange();
  if (dir > 0) {
    const after = sib.nextSibling;
    if (after && after.nodeType === 3) r.setStart(after, 0);
    else if (after) r.setStartBefore(after);
    else r.selectNodeContents(el), r.collapse(false);
  } else {
    const before = sib.previousSibling;
    if (before && before.nodeType === 3) r.setStart(before, (before.textContent || '').length);
    else if (before) r.setStartAfter(before);
    else r.selectNodeContents(el), r.collapse(true);
  }
  r.collapse(true);
  sel.removeAllRanges();
  sel.addRange(r);
}

/** 删除与光标紧邻的整块标签：Backspace 删左边，Delete 删右边 */
export function removeAdjacentChip(
  el: HTMLElement, key: 'Backspace' | 'Delete', onRemove: (key: string) => void,
): boolean {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) return false;
  const range = sel.getRangeAt(0);
  if (!range.collapsed) return false;
  const parent: Node = range.startContainer;
  let target: HTMLElement | null = null;

  if (parent.nodeType === 3 && parent.parentNode === el) {
    const data = parent.textContent || '';
    const off = range.startOffset;
    if (key === 'Backspace') {
      const hasLeft = data.slice(0, off).replace(ZWSP_RE, '').length > 0;
      if (!hasLeft) target = prevChip(parent);
    } else {
      const hasRight = data.slice(off).replace(ZWSP_RE, '').length > 0;
      if (!hasRight) target = nextChip(parent);
    }
  } else if (parent === el) {
    const kids = Array.from(el.childNodes);
    const cur = kids[Math.min(range.startOffset, kids.length - 1)];
    if (cur instanceof HTMLElement && cur.dataset.chipKey) target = cur;
    else if (key === 'Backspace') {
      const left = kids[range.startOffset - 1];
      if (left instanceof HTMLElement && left.dataset.chipKey) target = left;
    }
  }
  if (!target) return false;
  onRemove(target.dataset.chipKey as string);
  return true;
}

/** 粘贴一律降级为纯文本，防止把外部富文本样式带进编辑器 */
export function insertPlainText(el: HTMLElement, text: string): void {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) {
    el.appendChild(document.createTextNode(text));
    return;
  }
  const range = sel.getRangeAt(0);
  range.deleteContents();
  const node = document.createTextNode(text);
  range.insertNode(node);
  range.setStartAfter(node);
  range.collapse(true);
  sel.removeAllRanges();
  sel.addRange(range);
}

/** 在光标处插入原子标签；面板开着时光标在搜索框上，落到末尾 */
export function insertChipNode(el: HTMLElement, chip: ComposerChip): void {
  const make = () => makeChipEl(chip.key, chip.name, chip.source, {
    removable: true,
    // store 那边摘掉挂载与草稿标记后，这里同步把节点从 DOM 摘掉：等 effect 整块 rebuild
    // 会连光标一起抹掉，用户接着打字就不知道落在哪儿了
    onRemove: (k) => { useAppStore.getState().removeChipFromDraft(k); dropChipNode(el, k); },
  });
  const sel = window.getSelection();
  const inEditor = !!sel && sel.rangeCount > 0 && el.contains(sel.anchorNode);
  if (!inEditor) {
    // 光标不在编辑器里（资源面板占着焦点）：追加到末尾，并且把插入点记在标签之后——
    // closeSummon 收回焦点后用户接着打字，就写在资源后面。这里不动 selection，
    // 改 range 会把焦点从面板搜索框抢过来。
    const last = el.lastChild;
    if (last instanceof Text) last.appendData(ZWSP);
    else el.appendChild(document.createTextNode(ZWSP));
    const node = make();
    el.appendChild(node);
    el.appendChild(document.createTextNode(ZWSP));
    pendingCaretAfter = node;
    return;
  }
  const range = sel!.getRangeAt(0);
  range.deleteContents();
  const before = document.createTextNode(ZWSP);
  const node = make();
  const after = document.createTextNode(ZWSP);
  range.insertNode(after);
  range.insertNode(node);
  range.insertNode(before);
  // 光标放到新标签之后：接着打字就写在资源后面
  range.setStart(after, 1);
  range.collapse(true);
  sel!.removeAllRanges();
  sel!.addRange(range);
}

/** 把光标放到文本末尾：外部灌入草稿（编辑重发、点建议卡）后还能接着打字 */
export function placeCaretEnd(el: HTMLElement): void {
  const sel = window.getSelection();
  if (!sel) return;
  const r = document.createRange();
  r.selectNodeContents(el);
  r.collapse(false);
  sel.removeAllRanges();
  sel.addRange(r);
  el.focus();
}

/** 面板占着焦点时插入的标签：等编辑器重新拿到焦点再把光标放过去 */
let pendingCaretAfter: HTMLElement | null = null;

/** 返回是否真的在待定位标签之后落了光标：false 表示没有可用的标签（调用方需要自己兜底放光标） */
export function placePendingCaret(el: HTMLElement): boolean {
  if (!pendingCaretAfter || !el.contains(pendingCaretAfter)) return false;
  const node = pendingCaretAfter;
  pendingCaretAfter = null;
  const after = node.nextSibling;
  const sel = window.getSelection();
  if (!sel) return false;
  const r = document.createRange();
  if (after && after.nodeType === 3) r.setStart(after, 1);
  else if (after) r.setStartBefore(after);
  else r.selectNodeContents(el), r.collapse(false);
  r.collapse(true);
  sel.removeAllRanges();
  sel.addRange(r);
  return true;
}

/** 从编辑器里摘掉某个标签节点（store 侧删除后调用，避免整块 rebuild 弄丢光标） */
export function dropChipNode(el: HTMLElement, key: string): void {
  el.querySelectorAll<HTMLElement>(`[data-chip-key="${cssEscape(key)}"]`).forEach((node) => {
    const roots = (node as any).__chipRoots as Root[] | undefined;
    roots?.forEach((r) => { try { r.unmount(); } catch { /* 已卸载 */ } });
    const prev = node.previousSibling;
    const next = node.nextSibling;
    // 相邻的两个零宽文本节点合并成一个，否则连续删两个标签后光标会卡在空节点之间
    const merge = prev && next && prev.nodeType === 3 && next.nodeType === 3;
    node.remove();
    if (merge) {
      const left = prev as Text;
      left.appendData((next as Text).data);
      next.remove();
    }
  });
}

const cssEscape = (s: string): string =>
  (window.CSS && typeof CSS.escape === 'function')
    ? CSS.escape(s) : s.replace(/["\\]/g, '\\$&');
