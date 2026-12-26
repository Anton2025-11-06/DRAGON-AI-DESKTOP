import React, { useEffect, useState } from 'react';
import { AlertTriangle, Loader2 } from 'lucide-react';

export interface DiagramPage { name: string; svg: string; bg?: string; }

type Pt = { x: number; y: number };

function esc(s: unknown): string {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function parseStyle(style: string | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const part of String(style || '').split(';')) {
    const t = part.trim();
    if (!t) continue;
    const i = t.indexOf('=');
    if (i < 0) out[t] = '1';
    else out[t.slice(0, i).trim()] = t.slice(i + 1).trim();
  }
  return out;
}

function cleanLabel(v: string | null): string {
  let s = String(v || '');
  if (!s) return '';
  if (/<[a-z][\s\S]*>/i.test(s)) {
    s = s.replace(/<br\s*\/?>/gi, '\n').replace(/<\/(div|p|li|tr|h\d|center)>/gi, '\n').replace(/<[^>]+>/g, '');
    try {
      const doc = new DOMParser().parseFromString(`<body>${s}</body>`, 'text/html');
      s = doc.body.textContent || '';
    } catch { /* keep raw */ }
  }
  return s.replace(/\u00a0/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
}

/** 多行居中/对齐文本（SVG tspan，每行独立 y 避免 dominant-baseline 兼容问题） */
function textLines(label: string, x: number, cy: number, fontSize: number, color: string, align?: string): string {
  const lines = label.split(/\r?\n/).slice(0, 24);
  const lh = Math.round(fontSize * 1.3);
  const startY = cy - (lines.length * lh) / 2 + lh / 2;
  const anchor = align === 'left' ? 'start' : align === 'right' ? 'end' : 'middle';
  const tspans = lines.map((ln, i) => `<tspan x="${x.toFixed(1)}" y="${(startY + i * lh).toFixed(1)}">${esc(ln)}</tspan>`).join('');
  return `<text text-anchor="${anchor}" dominant-baseline="central" font-size="${fontSize}" `
    + `font-family="'PingFang SC','Microsoft YaHei UI',sans-serif" fill="${esc(color)}">${tspans}</text>`;
}

function arrowHead(from: Pt, to: Pt, sw: number, color: string): string {
  const dx = to.x - from.x, dy = to.y - from.y;
  if (!dx && !dy) return '';
  const ang = Math.atan2(dy, dx);
  const size = Math.max(7, 4 + sw * 2.2);
  const a1 = ang + Math.PI - 0.42, a2 = ang + Math.PI + 0.42;
  const p1 = `${to.x.toFixed(1)},${to.y.toFixed(1)}`;
  const p2 = `${(to.x + Math.cos(a1) * size).toFixed(1)},${(to.y + Math.sin(a1) * size).toFixed(1)}`;
  const p3 = `${(to.x + Math.cos(a2) * size).toFixed(1)},${(to.y + Math.sin(a2) * size).toFixed(1)}`;
  return `<polygon points="${p1} ${p2} ${p3}" fill="${esc(color)}"/>`;
}

function polylineMid(pts: Pt[]): Pt {
  let total = 0;
  for (let i = 1; i < pts.length; i++) total += Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y);
  if (!total) return pts[0];
  let acc = 0;
  for (let i = 1; i < pts.length; i++) {
    const seg = Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y);
    if (acc + seg >= total / 2) {
      const t = seg ? (total / 2 - acc) / seg : 0;
      return { x: pts[i - 1].x + (pts[i].x - pts[i - 1].x) * t, y: pts[i - 1].y + (pts[i].y - pts[i - 1].y) * t };
    }
    acc += seg;
  }
  return pts[pts.length - 1];
}

// ============================== draw.io ==============================

function num(el: Element | null, attr: string): number {
  const v = Number(el?.getAttribute(attr) || 0);
  return Number.isFinite(v) ? v : 0;
}

function absOffset(id: string, cells: Map<string, { cell: Element; geom: Element | null }>, depth = 0): Pt {
  if (depth > 16) return { x: 0, y: 0 };
  const info = cells.get(id);
  if (!info) return { x: 0, y: 0 };
  const pid = info.cell.getAttribute('parent') || '';
  const p = pid ? cells.get(pid) : undefined;
  if (!p || !p.geom) return { x: 0, y: 0 };
  const up = absOffset(pid, cells, depth + 1);
  if (p.cell.getAttribute('vertex') !== '1') return up;
  return { x: up.x + num(p.geom, 'x'), y: up.y + num(p.geom, 'y') };
}

async function inflateDrawio(src: string): Promise<string> {
  const raw = atob(src.replace(/\s+/g, ''));
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  const DS: any = (globalThis as any).DecompressionStream;
  if (!DS) throw new Error('当前环境不支持解压 draw.io 图表');
  const attempt = async (fmt: string) => {
    const stream = (new Blob([bytes as any]).stream() as any).pipeThrough(new DS(fmt));
    return new Response(stream).text();
  };
  let xml = '';
  try { xml = await attempt('deflate-raw'); } catch { xml = await attempt('deflate'); }
  return decodeURIComponent(xml);
}

function drawioModelToSvg(model: Element, name: string): DiagramPage | null {
  const root = model.querySelector('root') || model;
  const cells = new Map<string, { cell: Element; geom: Element | null }>();
  root.querySelectorAll('mxCell').forEach((c) => {
    const id = c.getAttribute('id') || '';
    if (id) cells.set(id, { cell: c, geom: c.querySelector('mxGeometry') });
  });
  const vertices = new Map<string, { x: number; y: number; w: number; h: number; st: Record<string, string>; label: string }>();
  const edges: { pts: Pt[]; st: Record<string, string>; label: string }[] = [];
  cells.forEach((info, id) => {
    const c = info.cell;
    const st = parseStyle(c.getAttribute('style'));
    if (c.getAttribute('vertex') === '1' && info.geom) {
      const off = absOffset(id, cells);
      vertices.set(id, {
        x: off.x + num(info.geom, 'x'), y: off.y + num(info.geom, 'y'),
        w: Math.max(1, num(info.geom, 'width')), h: Math.max(1, num(info.geom, 'height')),
        st, label: cleanLabel(c.getAttribute('value')),
      });
      return;
    }
    if (c.getAttribute('edge') !== '1') return;
    const centerOf = (vid: string): Pt | null => {
      const v = vertices.get(vid);
      if (v) return { x: v.x + v.w / 2, y: v.y + v.h / 2 };
      const oi = cells.get(vid);
      if (!oi || !oi.geom) return null;
      const off = absOffset(vid, cells);
      return { x: off.x + num(oi.geom, 'x') + num(oi.geom, 'width') / 2,
        y: off.y + num(oi.geom, 'y') + num(oi.geom, 'height') / 2 };
    };
    const src = c.getAttribute('source') || '';
    const tgt = c.getAttribute('target') || '';
    const sp = info.geom?.querySelector('mxPoint[as="sourcePoint"]');
    const tp = info.geom?.querySelector('mxPoint[as="targetPoint"]');
    const p0 = src ? centerOf(src) : sp ? { x: num(sp, 'x'), y: num(sp, 'y') } : null;
    const pn = tgt ? centerOf(tgt) : tp ? { x: num(tp, 'x'), y: num(tp, 'y') } : null;
    const pts: Pt[] = [];
    if (p0) pts.push(p0);
    info.geom?.querySelectorAll('Array[as="points"] mxPoint').forEach((mp) => pts.push({ x: num(mp, 'x'), y: num(mp, 'y') }));
    if (pn) pts.push(pn);
    if (pts.length >= 2) edges.push({ pts, st, label: cleanLabel(c.getAttribute('value')) });
  });
  if (!vertices.size && !edges.length) return null;

  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  const grow = (x: number, y: number) => {
    minX = Math.min(minX, x); minY = Math.min(minY, y); maxX = Math.max(maxX, x); maxY = Math.max(maxY, y);
  };
  vertices.forEach((v) => { grow(v.x, v.y); grow(v.x + v.w, v.y + v.h); });
  edges.forEach((e) => e.pts.forEach((p) => grow(p.x, p.y)));
  if (!Number.isFinite(minX)) return null;

  const parts: string[] = [];
  for (const e of edges) {
    const st = e.st;
    const stroke = st.strokeColor && st.strokeColor !== 'none' ? st.strokeColor : 'var(--text-dim)';
    const sw = Math.max(1, Number(st.strokeWidth || 1.5) || 1.5);
    const dash = st.dashed === '1' ? ` stroke-dasharray="${Math.max(4, sw * 3)} ${Math.max(3, sw * 3)}"` : '';
    const ptsAttr = e.pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
    parts.push(`<polyline points="${ptsAttr}" fill="none" stroke="${esc(stroke)}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"${dash}/>`);
    if (st.endArrow !== 'none') parts.push(arrowHead(e.pts[e.pts.length - 2], e.pts[e.pts.length - 1], sw, stroke));
    if (st.startArrow && st.startArrow !== 'none') parts.push(arrowHead(e.pts[1], e.pts[0], sw, stroke));
    if (e.label) {
      const m = polylineMid(e.pts);
      parts.push(textLines(e.label, m.x, m.y - 8, 11, st.fontColor || 'var(--text)'));
    }
  }
  vertices.forEach((v) => {
    const st = v.st;
    const fill = st.fillColor && st.fillColor.toLowerCase() !== 'none' ? st.fillColor : 'none';
    const stroke = st.strokeColor && st.strokeColor.toLowerCase() !== 'none' ? st.strokeColor : 'var(--line-strong)';
    const sw = Math.max(1, Number(st.strokeWidth || 1.5) || 1.5);
    const dash = st.dashed === '1' ? ` stroke-dasharray="${Math.max(4, sw * 3)} ${Math.max(3, sw * 3)}"` : '';
    const op = st.opacity ? Math.max(0, Math.min(1, Number(st.opacity) / 100)) : 1;
    const paint = `fill="${esc(fill)}" stroke="${esc(stroke)}" stroke-width="${sw}"${dash} opacity="${op}"`;
    const shape = String(st.shape || '').toLowerCase();
    const cx = v.x + v.w / 2, cy = v.y + v.h / 2;
    if (shape === 'text') {
      // 纯文本：不画框
    } else if (shape === 'ellipse' || shape === 'doubleellipse') {
      parts.push(`<ellipse cx="${cx}" cy="${cy}" rx="${v.w / 2}" ry="${v.h / 2}" ${paint}/>`);
      if (shape === 'doubleellipse') {
        parts.push(`<ellipse cx="${cx}" cy="${cy}" rx="${Math.max(1, v.w / 2 - 5)}" ry="${Math.max(1, v.h / 2 - 5)}" fill="none" stroke="${esc(stroke)}" stroke-width="${sw}"/>`);
      }
    } else if (shape === 'rhombus') {
      parts.push(`<polygon points="${cx.toFixed(1)},${v.y} ${v.x + v.w},${cy.toFixed(1)} ${cx.toFixed(1)},${v.y + v.h} ${v.x},${cy.toFixed(1)}" ${paint}/>`);
    } else if (shape === 'triangle') {
      parts.push(`<polygon points="${cx.toFixed(1)},${v.y} ${v.x + v.w},${v.y + v.h} ${v.x},${v.y + v.h}" ${paint}/>`);
    } else if (shape === 'hexagon') {
      const dx = Math.min(v.w * 0.2, 22);
      parts.push(`<polygon points="${v.x + dx},${v.y} ${v.x + v.w - dx},${v.y} ${v.x + v.w},${cy} ${v.x + v.w - dx},${v.y + v.h} ${v.x + dx},${v.y + v.h} ${v.x},${cy}" ${paint}/>`);
    } else if (shape === 'cylinder' || shape === 'cylinder3') {
      const ry = Math.min(v.h * 0.16, 16);
      parts.push(`<path d="M ${v.x} ${v.y + ry} A ${v.w / 2} ${ry} 0 0 1 ${v.x + v.w} ${v.y + ry} L ${v.x + v.w} ${v.y + v.h - ry} A ${v.w / 2} ${ry} 0 0 1 ${v.x} ${v.y + v.h - ry} Z" ${paint}/>`);
    } else {
      const rx = st.rounded === '1' ? Math.min(10, Math.min(v.w, v.h) * 0.22) : 0;
      parts.push(`<rect x="${v.x}" y="${v.y}" width="${v.w}" height="${v.h}" rx="${rx.toFixed(1)}" ${paint}/>`);
    }
    if (v.label) {
      const fs = Math.max(8, Number(st.fontSize || 12) || 12);
      const hasFill = fill !== 'none';
      const color = st.fontColor || (hasFill ? '#1f1f1f' : 'var(--text)');
      let ty = cy;
      const blockH = v.label.split(/\r?\n/).length * Math.round(fs * 1.3);
      if (st.verticalAlign === 'top') ty = v.y + 4 + blockH / 2;
      else if (st.verticalAlign === 'bottom') ty = v.y + v.h - 4 - blockH / 2;
      const tx = st.align === 'left' ? v.x + 6 : st.align === 'right' ? v.x + v.w - 6 : cx;
      parts.push(textLines(v.label, tx, ty, fs, color, st.align));
    }
  });

  const pad = 28;
  const vb = `${(minX - pad).toFixed(0)} ${(minY - pad).toFixed(0)} ${(maxX - minX + pad * 2).toFixed(0)} ${(maxY - minY + pad * 2).toFixed(0)}`;
  return {
    name,
    svg: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${vb}" width="100%" height="100%" preserveAspectRatio="xMidYMid meet" role="img">${parts.join('')}</svg>`,
  };
}

async function parseDrawio(text: string): Promise<DiagramPage[]> {
  const doc = new DOMParser().parseFromString(text, 'text/xml');
  if (doc.querySelector('parsererror')) throw new Error('draw.io 文件格式不完整（可能仍在写入）');
  const pages: DiagramPage[] = [];
  const diagrams = Array.from(doc.querySelectorAll('mxfile > diagram'));
  if (diagrams.length) {
    for (let i = 0; i < diagrams.length; i++) {
      const d = diagrams[i];
      const name = d.getAttribute('name') || `第 ${i + 1} 页`;
      const inline = d.querySelector('mxGraphModel');
      if (inline) {
        const pg = drawioModelToSvg(inline, name);
        if (pg) pages.push(pg);
        continue;
      }
      const encoded = (d.textContent || '').trim();
      if (!encoded) continue;
      try {
        const xml = await inflateDrawio(encoded);
        const mdoc = new DOMParser().parseFromString(xml, 'text/xml');
        const model = mdoc.querySelector('mxGraphModel');
        const pg = model ? drawioModelToSvg(model, name) : null;
        if (pg) pages.push(pg);
      } catch { /* 单页解压失败跳过 */ }
    }
  } else {
    const model = doc.querySelector('mxGraphModel');
    const pg = model ? drawioModelToSvg(model, '图表') : null;
    if (pg) pages.push(pg);
  }
  if (!pages.length) throw new Error('draw.io 文件里没有可显示的页面');
  return pages;
}

// ============================== Excalidraw ==============================

const EXC_KNOWN = new Set(['rectangle', 'ellipse', 'diamond', 'text', 'line', 'arrow', 'freedraw', 'image', 'frame', 'magicframe', 'embeddable']);

function isLightColor(hex: string): boolean {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) return false;
  const h = m[1].length === 3 ? m[1].split('').map((c) => c + c).join('') : m[1];
  const r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
  return (0.299 * r + 0.587 * g + 0.114 * b) > 150;
}

function excBounds(el: any): { x1: number; y1: number; x2: number; y2: number } {
  const ex = Number(el.x || 0), ey = Number(el.y || 0);
  let x1 = ex, y1 = ey;
  let w = Number(el.width || 0), h = Number(el.height || 0);
  if ((el.type === 'line' || el.type === 'arrow' || el.type === 'freedraw') && Array.isArray(el.points) && el.points.length) {
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    for (const p of el.points) {
      if (!Array.isArray(p)) continue;
      a = Math.min(a, Number(p[0] || 0)); c = Math.max(c, Number(p[0] || 0));
      b = Math.min(b, Number(p[1] || 0)); d = Math.max(d, Number(p[1] || 0));
    }
    if (Number.isFinite(a)) { x1 = ex + a; y1 = ey + b; w = c - a; h = d - b; }
  } else if (el.type === 'text' && (!w || !h)) {
    const fs = Number(el.fontSize || 20);
    const lines = String(el.text || '').split('\n');
    w = w || Math.max(fs * 0.7 * Math.max(1, ...lines.map((l) => l.length)), fs);
    h = h || lines.length * fs * 1.25;
  }
  let x2 = x1 + Math.max(0, w), y2 = y1 + Math.max(0, h);
  if (el.angle) {
    const cx = ex + Number(el.width || 0) / 2, cy = ey + Number(el.height || 0) / 2;
    const cos = Math.cos(el.angle), sin = Math.sin(el.angle);
    const cs = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]].map(([px, py]) => {
      const dx = px - cx, dy = py - cy;
      return [cx + dx * cos - dy * sin, cy + dx * sin + dy * cos];
    });
    x1 = Math.min(...cs.map((p) => p[0])); x2 = Math.max(...cs.map((p) => p[0]));
    y1 = Math.min(...cs.map((p) => p[1])); y2 = Math.max(...cs.map((p) => p[1]));
  }
  return { x1: Math.min(x1, x2), y1: Math.min(y1, y2), x2: Math.max(x1, x2), y2: Math.max(y1, y2) };
}

function excStroke(el: any, fallback: string): string {
  return el.strokeColor && el.strokeColor !== 'transparent' ? String(el.strokeColor) : fallback;
}

function excArrowHead(pts: [number, number][], color: string, sw: number): string {
  if (pts.length < 2) return '';
  const [x2, y2] = pts[pts.length - 1], [x1, y1] = pts[pts.length - 2];
  const dx = x2 - x1, dy = y2 - y1;
  if (!dx && !dy) return '';
  const ang = Math.atan2(dy, dx), size = Math.max(10, 6 + sw * 2.4);
  const a1 = ang + Math.PI - 0.4, a2 = ang + Math.PI + 0.4;
  const p = (a: number) => `${(x2 + Math.cos(a) * size).toFixed(1)},${(y2 + Math.sin(a) * size).toFixed(1)}`;
  return `<polygon points="${x2.toFixed(1)},${y2.toFixed(1)} ${p(a1)} ${p(a2)}" fill="${esc(color)}"/>`;
}

function excElementSvg(el: any, files: Record<string, any>, textFallback: string): string {
  const type = String(el.type || '');
  const x = Number(el.x || 0), y = Number(el.y || 0);
  const w = Number(el.width || 0), h = Number(el.height || 0);
  const opN = Number.isFinite(Number(el.opacity)) ? Math.max(0, Math.min(1, Number(el.opacity) / 100)) : 1;
  const sw = Math.max(1, Number(el.strokeWidth || 1) || 1);
  const stroke = excStroke(el, textFallback);
  const fill = el.backgroundColor && el.backgroundColor !== 'transparent' ? String(el.backgroundColor) : 'none';
  const dash = el.strokeStyle === 'dashed' ? ` stroke-dasharray="${sw * 4} ${sw * 4}"`
    : el.strokeStyle === 'dotted' ? ` stroke-dasharray="${sw * 1.2} ${sw * 2.4}"` : '';
  const op = opN < 1 ? ` opacity="${opN}"` : '';
  const tr = el.angle
    ? ` transform="rotate(${(el.angle * 180 / Math.PI).toFixed(2)} ${(x + w / 2).toFixed(1)} ${(y + h / 2).toFixed(1)})"` : '';
  const paint = `fill="${esc(fill)}" stroke="${esc(stroke)}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"${dash}${op}`;
  const cx = x + w / 2, cy = y + h / 2;
  if (type === 'rectangle') {
    const rx = el.roundness?.type === 3 ? Math.min(w, h) * 0.25
      : el.roundness?.type === 2 ? Math.min(12, Math.min(w, h) * 0.2) : 0;
    return `<rect x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}" rx="${Math.max(0, rx).toFixed(1)}" ${paint}${tr}/>`;
  }
  if (type === 'ellipse') {
    return `<ellipse cx="${cx}" cy="${cy}" rx="${Math.abs(w) / 2}" ry="${Math.abs(h) / 2}" ${paint}${tr}/>`;
  }
  if (type === 'diamond') {
    return `<polygon points="${cx},${y} ${x + w},${cy} ${cx},${y + h} ${x},${cy}" ${paint}${tr}/>`;
  }
  if (type === 'line' || type === 'arrow' || type === 'freedraw') {
    const pts: [number, number][] = (Array.isArray(el.points) ? el.points : [])
      .map((p: any) => [x + Number(p[0] || 0), y + Number(p[1] || 0)] as [number, number]);
    if (!pts.length) return '';
    const attr = pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
    let out = `<polyline points="${attr}" fill="none" stroke="${esc(stroke)}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round"${dash}${op}/>`;
    if (type === 'arrow' && el.endArrowhead !== null && el.endArrowhead !== 'none') out += excArrowHead(pts, stroke, sw);
    if (type === 'arrow' && el.startArrowhead) out += excArrowHead([...pts].reverse(), stroke, sw);
    return `<g${tr}>${out}</g>`;
  }
  if (type === 'text') {
    const txt = String(el.text || '');
    if (!txt) return '';
    const fs = Math.max(8, Number(el.fontSize || 20) || 20);
    const ff = el.fontFamily === 3 ? "'Cascadia Code', Consolas, monospace"
      : el.fontFamily === 1 ? "'Segoe Print', 'Comic Sans MS', cursive"
        : "'PingFang SC', 'Microsoft YaHei UI', sans-serif";
    const lines = txt.split('\n');
    const lh = fs * 1.25;
    const anchor = el.textAlign === 'center' ? 'middle' : el.textAlign === 'right' ? 'end' : 'start';
    const tx = el.textAlign === 'center' ? x + w / 2 : el.textAlign === 'right' ? x + w : x;
    const totalH = lines.length * lh;
    let startY = y + fs;
    if (el.verticalAlign === 'middle') startY = y + (h - totalH) / 2 + fs * 0.92;
    else if (el.verticalAlign === 'bottom') startY = y + h - totalH + fs * 0.92;
    const tspans = lines.map((ln, i) => `<tspan x="${tx}" y="${(startY + i * lh).toFixed(1)}">${esc(ln)}</tspan>`).join('');
    return `<text font-size="${fs}" font-family="${esc(ff)}" fill="${esc(stroke)}" text-anchor="${anchor}"${op}${tr}>${tspans}</text>`;
  }
  if (type === 'image') {
    const href = el.fileId ? files[el.fileId]?.dataURL : null;
    if (typeof href === 'string' && href) {
      return `<image x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}" href="${esc(href)}" preserveAspectRatio="none"${op}${tr}/>`;
    }
    return `<rect x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}" fill="var(--fill-2)" stroke="var(--line)" stroke-dasharray="4 3"${tr}/>`
      + `<text x="${cx}" y="${cy}" text-anchor="middle" dominant-baseline="central" font-size="12" fill="var(--text-faint)">图片</text>`;
  }
  if (type === 'frame' || type === 'magicframe') {
    const nm = String(el.name || '');
    return `<rect x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}" fill="none" stroke="var(--line-strong)" stroke-width="1" stroke-dasharray="6 4"/>`
      + (nm ? `<text x="${x + 8}" y="${y - 6}" font-size="12" fill="var(--text-faint)">${esc(nm)}</text>` : '');
  }
  if (type === 'embeddable') {
    return `<rect x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}" fill="var(--fill-2)" stroke="var(--line)"${tr}/>`;
  }
  return '';
}

function parseExcalidraw(text: string): DiagramPage {
  let data: any;
  try { data = JSON.parse(text); } catch { throw new Error('画布 JSON 还不完整（文件可能仍在写入）'); }
  const raw: any[] = Array.isArray(data) ? data : (data?.elements || []);
  const files: Record<string, any> = (!Array.isArray(data) && data?.files) ? data.files : {};
  const els = raw.filter((el) => el && !el.isDeleted && EXC_KNOWN.has(String(el.type || '')));
  if (!els.length) throw new Error('画布里还没有可显示的元素');
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const el of els) {
    const b = excBounds(el);
    minX = Math.min(minX, b.x1); minY = Math.min(minY, b.y1);
    maxX = Math.max(maxX, b.x2); maxY = Math.max(maxY, b.y2);
  }
  const bgRaw = typeof data?.appState?.viewBackgroundColor === 'string' ? data.appState.viewBackgroundColor : '';
  const bg = bgRaw && bgRaw !== 'transparent' ? bgRaw : undefined;
  const textFallback = bg && isLightColor(bg) ? '#1f1f1f' : 'var(--text)';
  const pad = 48;
  const vb = `${Math.round(minX - pad)} ${Math.round(minY - pad)} ${Math.round(maxX - minX + pad * 2)} ${Math.round(maxY - minY + pad * 2)}`;
  const body = els.map((el) => excElementSvg(el, files, textFallback)).join('');
  return {
    name: '画布',
    bg,
    svg: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${vb}" width="100%" height="100%" preserveAspectRatio="xMidYMid meet" role="img">${body}</svg>`,
  };
}

/**
 * draw.io / Excalidraw 图表预览（SVG 矢量渲染，随文件监视实时重绘）：
 * - draw.io：解析 mxGraphModel 的顶点/连线（含压缩 diagram 的 raw-deflate 解压、
 *   组合嵌套偏移、ellipse/rhombus/hexagon/cylinder/rounded 形状与箭头），多页 tab 切换；
 * - Excalidraw：解析 elements 的 rectangle/ellipse/diamond/text/line/arrow/freedraw/
 *   image/frame（含旋转、虚线、圆角、箭头、内嵌图片 dataURL）。
 */
export default function DiagramPreview({ text, format }: { text: string; format: 'drawio' | 'excalidraw' }) {
  const [state, setState] = useState<{ loading: boolean; error?: string; pages?: DiagramPage[] }>({ loading: true });
  const [active, setActive] = useState(0);

  useEffect(() => {
    let dead = false;
    setState((s) => ({ ...s, loading: true, error: undefined }));
    (async () => {
      try {
        if (!String(text || '').trim()) throw new Error('文件内容为空');
        const pages = format === 'excalidraw' ? [parseExcalidraw(text)] : await parseDrawio(text);
        if (dead) return;
        setState({ loading: false, pages });
        setActive((i) => (i < pages.length ? i : 0));
      } catch (e: any) {
        if (!dead) setState({ loading: false, error: String(e?.message || e) });
      }
    })();
    return () => { dead = true; };
  }, [text, format]);

  if (state.error) {
    return (
      <div className="artifact-note err">
        <AlertTriangle size={14} /> 图表解析失败：{state.error}
        {state.pages?.length ? null : <span className="small faint">（文件写完后会自动重试）</span>}
      </div>
    );
  }
  const pages = state.pages || [];
  const page = pages[active] || pages[0];
  if (!page) {
    return <div className="artifact-note"><Loader2 size={14} className="spin" /> 正在解析图表…</div>;
  }
  return (
    <div className="diagram-preview">
      <div className="diagram-stage" style={page.bg ? { background: page.bg } : undefined}
        dangerouslySetInnerHTML={{ __html: page.svg }} />
      {pages.length > 1 && (
        <div className="sheet-foot">
          <span className="small faint">{format === 'excalidraw' ? 'Excalidraw' : 'draw.io'} · {pages.length} 页</span>
          <div className="sheet-tabs">
            {pages.map((p, i) => (
              <button key={`${p.name}-${i}`} className={`sheet-tab ${i === active ? 'active' : ''}`}
                title={p.name} onClick={() => setActive(i)}>{p.name}</button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
