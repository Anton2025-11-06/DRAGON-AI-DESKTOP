import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Loader2, Table2 } from 'lucide-react';
import { api, artifactExt } from '../../api/client';

const MAX_ROWS = 300;
const MAX_COLS = 60;

interface SheetData {
  name: string;
  rows: string[][];
  truncated: boolean;
  totalRows: number;
  totalCols: number;
}

function colName(i: number): string {
  let s = '';
  let n = i;
  while (n >= 0) {
    s = String.fromCharCode(65 + (n % 26)) + s;
    n = Math.floor(n / 26) - 1;
  }
  return s;
}

/**
 * 表格预览（CSV / TSV / XLSX / XLS / ET 等）：
 * - 文本表格直接解析字符串（流式写 CSV 时随 watch 刷新重解析）；
 * - 二进制工作簿通过 /workspace/raw 取字节交给 SheetJS；
 * - 多工作表用底部 tab 切换；首行按列标 A/B/C、左列行号，超限截断并提示。
 */
export default function SheetPreview({ path, name, rev, isTextSheet, text }: {
  path: string;
  name: string;
  rev: string;
  isTextSheet: boolean;
  text?: string | null;
}) {
  const [state, setState] = useState<{ loading: boolean; error?: string; sheets?: SheetData[] }>({
    loading: true,
  });
  const [active, setActive] = useState(0);
  const ext = artifactExt(name || path);

  useEffect(() => {
    let dead = false;
    setState((s) => ({ ...s, loading: true, error: undefined }));
    (async () => {
      try {
        if (!isTextSheet && !rev) return;
        if (isTextSheet && (text === undefined || text === null)) return;
        const XLSX = await import('xlsx');
        let wb: any;
        if (isTextSheet) {
          const src = String(text ?? '').replace(/^\ufeff/, '');
          if (!src.trim()) throw new Error('文件内容为空');
          wb = XLSX.read(src, { type: 'string', ...(ext === 'tsv' ? { FS: '\t' } : {}) });
        } else {
          const resp = await fetch(api.workspaceRawUrl(path, rev), { cache: 'no-store' });
          if (!resp.ok) throw new Error(`读取失败 HTTP ${resp.status}`);
          const buf = await resp.arrayBuffer();
          if (buf.byteLength === 0) throw new Error('文件内容为空');
          wb = XLSX.read(new Uint8Array(buf), { type: 'array' });
        }
        if (dead) return;
        const names: string[] = wb?.SheetNames?.length ? wb.SheetNames : [];
        const sheets: SheetData[] = names.map((sheetName) => {
          const ws = wb.Sheets[sheetName];
          const aoa: any[][] = ws
            ? (XLSX.utils.sheet_to_json(ws, {
                header: 1, raw: false, defval: '', blankrows: false,
              }) as any[][])
            : [];
          const totalRows = aoa.length;
          const totalCols = aoa.reduce((m, r) => Math.max(m, Array.isArray(r) ? r.length : 0), 0);
          const rows = aoa.slice(0, MAX_ROWS).map((r) => (
            Array.isArray(r)
              ? r.slice(0, MAX_COLS).map((c) => (c == null ? '' : String(c)))
              : []
          ));
          // 补齐列宽：短行也渲染到总列数（最多 MAX_COLS），表格网格才整齐
          const cols = Math.min(MAX_COLS, totalCols);
          for (const row of rows) {
            while (row.length < cols) row.push('');
          }
          return {
            name: sheetName, rows, totalRows, totalCols,
            truncated: totalRows > MAX_ROWS || totalCols > MAX_COLS,
          };
        });
        if (!sheets.length) throw new Error('工作簿里没有工作表');
        const nextState = { loading: false, sheets };
        setState(nextState);
        setActive((i) => (i < sheets.length ? i : 0));
      } catch (e: any) {
        if (!dead) setState({ loading: false, error: String(e?.message || e) });
      }
    })();
    return () => { dead = true; };
  }, [path, rev, isTextSheet, text, ext]);

  const sheet = state.sheets?.[active];
  const colCount = useMemo(() => {
    if (!sheet) return 0;
    return Math.min(MAX_COLS, Math.max(sheet.totalCols, 1));
  }, [sheet]);

  if (state.error) {
    return (
      <div className="artifact-note err">
        <AlertTriangle size={14} /> 表格解析失败：{state.error}
      </div>
    );
  }
  if (!state.sheets) {
    return (
      <div className="artifact-note">
        <Loader2 size={14} className="spin" /> 正在解析表格…
      </div>
    );
  }
  return (
    <div className="sheet-preview">
      <div className="sheet-scroll">
        {sheet && sheet.rows.length > 0 ? (
          <table className="sheet-table">
            <thead>
              <tr>
                <th className="sheet-corner" />
                {Array.from({ length: colCount }).map((_, i) => (
                  <th key={i} className="sheet-colhead">{colName(i)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sheet.rows.map((row, r) => (
                <tr key={r}>
                  <th className="sheet-rowhead">{r + 1}</th>
                  {row.map((cell, c) => (
                    <td key={c} title={cell.length > 120 ? cell : undefined}>{cell}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="artifact-note" style={{ padding: 20 }}>
            <Table2 size={14} /> 这个工作表是空的
          </div>
        )}
      </div>
      <div className="sheet-foot">
        <span className="small faint">
          {sheet ? `${sheet.totalRows.toLocaleString()} 行 × ${sheet.totalCols.toLocaleString()} 列` : ''}
          {sheet?.truncated ? ` · 仅预览前 ${MAX_ROWS} 行 / ${MAX_COLS} 列` : ''}
        </span>
        {(state.sheets?.length || 0) > 1 && (
          <div className="sheet-tabs">
            {state.sheets!.map((s, i) => (
              <button key={s.name} className={`sheet-tab ${i === active ? 'active' : ''}`}
                title={s.name} onClick={() => setActive(i)}>
                {s.name}
              </button>
            ))}
          </div>
        )}
        {state.loading && <Loader2 size={12} className="spin faint" />}
      </div>
    </div>
  );
}
