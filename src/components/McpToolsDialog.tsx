import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  X, RefreshCw, Loader2, ChevronRight, ChevronDown, Play, ArrowLeft,
  Wrench, CheckCircle2, AlertTriangle,
} from 'lucide-react';
import { api } from '../api/client';
import { openExternal, useAppStore } from '../store/useAppStore';

/**
 * MCP 连接器「测试连接 · 工具列表与工具测试」弹窗（对齐云端 ToolsModal + ToolTestModal）。
 *
 * - 打开即调 GET /connectors/{id}/tools：tools/list 本身就是一次真握手
 *   （initialize + tools/list），成功回执带工具数量、耗时与每个工具的 inputSchema；
 * - 工具行可展开参数表（参数名/类型/必填/说明；无 properties 时展示原始 JSON Schema）；
 * - 点「测试」按 inputSchema 生成参数表单（或直接编辑 JSON），调
 *   POST /connectors/{id}/call-tool 发起 tools/call，展示返回内容 / 资源 / 结构化输出 / 错误。
 */

interface McpParamRow {
  name: string;
  type: string;
  required: boolean;
  desc: string;
  enumValues?: string[];
}

/** object/array 之外的类型都能用普通输入框表达 */
const JSON_VALUE_TYPES = ['array', 'object'];
const JSON_ARG_EXAMPLE = '{"key": "value"}';
const JSON_TYPE_HINT = `JSON 值，例如 ${JSON_ARG_EXAMPLE} 或 [1, 2]`;

/** Schema 常用 anyOf/oneOf 表达可空类型，取第一个非 null（与云端 schema.ts 同口径） */
function paramType(prop: any): string {
  const direct = prop?.type;
  if (typeof direct === 'string' && direct) return direct;
  const union = [...(prop?.anyOf || []), ...(prop?.oneOf || [])]
    .map((item: any) => item?.type)
    .filter((item: string) => item && item !== 'null');
  if (union.length > 0) return union.join('/');
  if (Array.isArray(prop?.enum) && prop.enum.length > 0) return 'enum';
  if (prop?.properties) return 'object';
  if (prop?.items) return 'array';
  return 'any';
}

/**
 * JSON Schema → 参数行数组。
 * 必填两种写法都认：顶层 required 数组，或字段级 required: true。
 * 无 properties 返回 null（区别于「有参数但 0 必填」）。
 */
function schemaParams(schema?: any): McpParamRow[] | null {
  const props = schema?.properties;
  if (!props || typeof props !== 'object' || Array.isArray(props)) return null;
  const requiredList = Array.isArray(schema?.required) ? schema.required : [];
  return Object.entries(props).map(([name, prop]: [string, any]) => ({
    name,
    type: paramType(prop),
    required: requiredList.includes(name) || prop?.required === true,
    desc: prop?.description || prop?.title || '',
    enumValues: Array.isArray(prop?.enum) ? prop.enum.map(String) : undefined,
  }));
}

function paramsSummary(rows: McpParamRow[] | null): string {
  if (!rows) return '';
  const required = rows.filter((row) => row.required).length;
  return required > 0
    ? `${rows.length} 个参数 · ${required} 必填`
    : `${rows.length} 个参数`;
}

/** 类型判定用集合：union 类型（如 "string/null"）也要能命中 */
function typeHit(type: string, targets: string[]): boolean {
  return type.split('/').some((item) => targets.includes(item.trim()));
}

/** 云端与本地回执字段兼容（inputSchema / input_schema） */
function toolSchema(tool: any): any {
  return tool?.inputSchema ?? tool?.input_schema ?? {};
}

/** 结果里的资源链接分三类：图片直接显示、音频给播放器、其余当链接 */
function urlKind(url: string): 'audio' | 'image' | 'link' {
  if (url.startsWith('data:image/')) return 'image';
  if (url.startsWith('data:audio/')) return 'audio';
  return 'link';
}

/**
 * 工具清单（弹窗与表单测试结果共用）：
 * 每行展示工具名 / 描述 / 参数摘要，可展开参数表或原始 JSON Schema。
 */
export function ToolList({ tools, onTest }: { tools: any[]; onTest?: (tool: any) => void }) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const toggle = (name: string) => setExpanded((m) => ({ ...m, [name]: !m[name] }));

  return (
    <div className="tool-list">
      {tools.map((tool, index) => {
        const rows = schemaParams(toolSchema(tool));
        const open = !!expanded[tool.name];
        const schema = toolSchema(tool);
        return (
          <div className={`tool-row ${open ? 'open' : ''}`} key={tool.name || index}>
            <div className="tool-row-head">
              <button className="icon-btn tool-expand"
                title={open ? '收起参数详情' : '展开参数详情'}
                onClick={() => toggle(tool.name)}>
                {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              </button>
              <div className="tool-row-main" onClick={() => toggle(tool.name)}>
                <div className="row" style={{ gap: 6, flexWrap: 'wrap' }}>
                  <strong className="mono tool-name">{tool.name || '(未命名工具)'}</strong>
                  {rows
                    ? <span className="badge">{paramsSummary(rows)}</span>
                    : <span className="badge">无参数</span>}
                </div>
                {tool.description && (
                  <div className="small muted tool-desc" title={tool.description}>
                    {tool.description}
                  </div>
                )}
              </div>
              {onTest && (
                <button className="btn sm tool-test-btn" onClick={() => onTest(tool)}>
                  <Play size={12} /> 测试
                </button>
              )}
            </div>
            {open && (
              <div className="tool-schema">
                {rows ? (
                  <table className="tool-param-table">
                    <thead>
                      <tr>
                        <th>参数名</th>
                        <th>类型</th>
                        <th>必填</th>
                        <th>说明</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((p) => (
                        <tr key={p.name}>
                          <td className="mono tool-param-name">{p.name}</td>
                          <td className="mono">{p.type}</td>
                          <td>
                            {p.required
                              ? <span className="badge wait">必填</span>
                              : <span className="badge">选填</span>}
                          </td>
                          <td className="tool-param-desc-cell">{p.desc || '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <>
                    <div className="tool-schema-label">原始 JSON Schema（该工具未声明 properties）</div>
                    <pre className="tools-pre">{JSON.stringify(schema ?? {}, null, 2)}</pre>
                  </>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

/** 参数表单初值：枚举/布尔给个默认选项，其余留空（空=不传，交给服务端默认值） */
function initialValues(rows: McpParamRow[]): Record<string, string> {
  const init: Record<string, string> = {};
  for (const row of rows) {
    if (row.enumValues?.length) init[row.name] = row.enumValues[0];
    else if (row.type === 'boolean') init[row.name] = 'false';
    else init[row.name] = '';
  }
  return init;
}

/** 单个工具的参数表单 + 调用结果（对齐云端 ToolTestModal） */
function ToolTestPanel({ connectorId, tool }: { connectorId: number; tool: any }) {
  const { notify } = useAppStore();
  const rows = useMemo(() => schemaParams(toolSchema(tool)) ?? [], [tool]);
  const noSchema = rows.length === 0;
  const [values, setValues] = useState<Record<string, string>>(() => initialValues(rows));
  const [rawJson, setRawJson] = useState('{}');
  const [useRaw, setUseRaw] = useState(noSchema);
  const [calling, setCalling] = useState(false);
  const [result, setResult] = useState<any | null>(null);
  const [failMessage, setFailMessage] = useState('');
  const [formError, setFormError] = useState('');
  const [elapsed, setElapsed] = useState(0);

  /** 组装调用参数；校验不通过时返回 null（不发起调用） */
  const buildArgs = (): Record<string, any> | null => {
    if (useRaw) {
      try {
        const parsed = JSON.parse(rawJson || '{}');
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setFormError(`参数必须是 JSON 对象，例如 ${JSON_ARG_EXAMPLE}`);
          return null;
        }
        return parsed as Record<string, any>;
      } catch {
        setFormError('参数不是合法 JSON，请检查引号与逗号');
        return null;
      }
    }
    const args: Record<string, any> = {};
    for (const row of rows) {
      const raw = values[row.name];
      if (raw === undefined || raw === null || String(raw).trim() === '') {
        if (row.required) {
          setFormError(`请填写必填参数「${row.name}」`);
          return null;
        }
        // 未填的可选参数不传：传 null 会被部分服务端判成类型错误
        continue;
      }
      if (typeHit(row.type, JSON_VALUE_TYPES)) {
        try {
          args[row.name] = JSON.parse(String(raw));
        } catch {
          setFormError(`参数「${row.name}」需要合法 JSON（${row.type}）`);
          return null;
        }
      } else if (typeHit(row.type, ['number', 'integer'])) {
        const num = Number(raw);
        if (!Number.isFinite(num)) {
          setFormError(`参数「${row.name}」需要数字`);
          return null;
        }
        args[row.name] = num;
      } else if (typeHit(row.type, ['boolean'])) {
        args[row.name] = String(raw) === 'true';
      } else {
        args[row.name] = String(raw);
      }
    }
    return args;
  };

  const handleCall = async () => {
    setFormError('');
    const args = buildArgs();
    if (!args) return;
    setCalling(true);
    setResult(null);
    setFailMessage('');
    const start = performance.now();
    try {
      const res = await api.callConnectorTool(connectorId, String(tool.name), args);
      setElapsed(Math.round(performance.now() - start));
      setResult(res || { content: '', urls: [], isError: false, structured: null });
    } catch (e: any) {
      setElapsed(Math.round(performance.now() - start));
      setFailMessage(String(e?.message || e || '工具调用失败'));
    } finally {
      setCalling(false);
    }
  };

  const openLink = async (url: string) => {
    const ok = await openExternal(url);
    if (!ok) notify('未能打开浏览器，请手动复制链接访问');
  };

  const hasContent = !!(result?.content);
  const urls: string[] = Array.isArray(result?.urls) ? result.urls : [];
  const hasStructured = result?.structured !== null && result?.structured !== undefined;

  return (
    <div>
      {tool.description && <div className="tools-test-desc">{tool.description}</div>}
      {!useRaw && (
        <div className="tool-params-form">
          <div className="tool-param-head">
            <span>参数名</span>
            <span>类型</span>
            <span>必填</span>
            <span>取值</span>
          </div>
          {rows.map((row) => {
            const val = values[row.name] ?? '';
            const setVal = (v: string) => setValues((m) => ({ ...m, [row.name]: v }));
            return (
              <div className="tool-param-line" key={row.name}>
                <span className="mono tool-param-name">{row.name}</span>
                <span className="mono faint small">{row.type}</span>
                <span>
                  {row.required
                    ? <span className="badge wait">必填</span>
                    : <span className="badge">选填</span>}
                </span>
                <div className="tool-param-input">
                  {row.enumValues?.length ? (
                    <select className="select" value={val} onChange={(e) => setVal(e.target.value)}>
                      <option value="">（不传）</option>
                      {row.enumValues.map((item) => (
                        <option key={item} value={item}>{item}</option>
                      ))}
                    </select>
                  ) : typeHit(row.type, ['boolean']) ? (
                    <select className="select" value={val || 'false'} onChange={(e) => setVal(e.target.value)}>
                      <option value="true">true</option>
                      <option value="false">false</option>
                    </select>
                  ) : typeHit(row.type, JSON_VALUE_TYPES) ? (
                    <textarea className="textarea mono" rows={2} value={val}
                      placeholder={JSON_TYPE_HINT}
                      onChange={(e) => setVal(e.target.value)} />
                  ) : typeHit(row.type, ['number', 'integer']) ? (
                    <input className="input" type="number" value={val}
                      placeholder="留空则不传"
                      onChange={(e) => setVal(e.target.value)} />
                  ) : (
                    <input className="input" value={val}
                      placeholder="留空则不传"
                      onChange={(e) => setVal(e.target.value)} />
                  )}
                  {row.desc && <div className="tool-param-desc">{row.desc}</div>}
                </div>
              </div>
            );
          })}
        </div>
      )}
      {useRaw && (
        <div className="field">
          <label>调用参数（JSON）</label>
          <textarea className="textarea mono" rows={6} value={rawJson}
            placeholder={JSON_ARG_EXAMPLE}
            onChange={(e) => setRawJson(e.target.value)} />
        </div>
      )}
      <div className="tools-test-foot">
        <label className="tools-raw-toggle">
          <input type="checkbox" checked={useRaw} onChange={(e) => setUseRaw(e.target.checked)} />
          直接编辑 JSON{noSchema ? '（该工具未提供参数定义）' : ''}
        </label>
        <button className="btn primary" disabled={calling} onClick={handleCall}>
          {calling ? <Loader2 size={13} className="spin" /> : <Play size={13} />} 测试
        </button>
      </div>
      {formError && <div className="test-result err tools-form-err">{formError}</div>}
      {calling ? (
        <div className="tools-result-empty">调用中，STDIO 连接还需先拉起服务进程…</div>
      ) : failMessage ? (
        <div className="test-result err tools-result-err">{failMessage}</div>
      ) : result ? (
        <div className="tools-result">
          <div className={`test-result ${result.isError ? 'err' : 'ok'}`}>
            {result.isError ? '工具返回错误' : `调用成功（${elapsed}ms）`}
          </div>
          {hasContent && (
            <div className="tools-result-sec">
              <div className="tools-result-title">返回内容</div>
              <pre className="tools-pre">{String(result.content)}</pre>
            </div>
          )}
          {urls.length > 0 && (
            <div className="tools-result-sec">
              <div className="tools-result-title">资源（{urls.length}）</div>
              <div className="tools-result-urls">
                {urls.map((url, index) => {
                  const kind = urlKind(url);
                  if (kind === 'image') {
                    return <img key={index} src={url} className="tools-result-img" alt="" />;
                  }
                  if (kind === 'audio') {
                    return <audio key={index} src={url} controls className="tools-result-audio" />;
                  }
                  return (
                    <a key={index} href={url} className="tools-result-link"
                      onClick={(ev) => { ev.preventDefault(); void openLink(url); }}>
                      {url}
                    </a>
                  );
                })}
              </div>
            </div>
          )}
          {hasStructured && (
            <div className="tools-result-sec">
              <div className="tools-result-title">结构化输出</div>
              <pre className="tools-pre">{JSON.stringify(result.structured, null, 2)}</pre>
            </div>
          )}
          {!hasContent && urls.length === 0 && !hasStructured && (
            <div className="tools-result-empty">工具没有返回任何内容</div>
          )}
        </div>
      ) : (
        <div className="tools-result-empty">填写参数后点「测试」查看调用结果</div>
      )}
    </div>
  );
}

interface Props {
  connector: any;
  onClose: () => void;
}

export default function McpToolsDialog({ connector, onClose }: Props) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [items, setItems] = useState<any[]>([]);
  const [responseTime, setResponseTime] = useState<number | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [testTool, setTestTool] = useState<any | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res: any = await api.connectorTools(connector.id);
      setItems(Array.isArray(res?.items) ? res.items : []);
      setResponseTime(typeof res?.responseTime === 'number' ? res.responseTime : null);
      setLoaded(true);
    } catch (e: any) {
      setItems([]);
      setResponseTime(null);
      setLoaded(false);
      setError(String(e?.message || e || '获取工具列表失败'));
    } finally {
      setLoading(false);
    }
  }, [connector.id]);

  useEffect(() => { void load(); }, [load]);

  const title = testTool
    ? `测试工具 · ${testTool.name || ''}`
    : `测试连接 · 工具列表 · ${connector.name || ''}`;

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal tools-modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div className="tools-modal-title">
            {testTool ? (
              <button className="icon-btn" title="返回工具列表" onClick={() => setTestTool(null)}>
                <ArrowLeft size={15} />
              </button>
            ) : (
              <Wrench size={14} />
            )}
            <span title={title}>{title}</span>
          </div>
          <button className="icon-btn" onClick={onClose} title="关闭"><X size={15} /></button>
        </div>
        <div className="modal-body">
          {testTool ? (
            <ToolTestPanel key={`${connector.id}-${testTool.name || 'tool'}`}
              connectorId={connector.id} tool={testTool} />
          ) : (
            <>
              {loading && (
                <div className="cli-status">
                  <Loader2 size={16} className="spin" />
                  <span>正在连接服务并获取工具列表……</span>
                </div>
              )}
              {!loading && error && (
                <div className="test-result err tools-connect-err">
                  <AlertTriangle size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                  连接失败：{error}
                </div>
              )}
              {!loading && !error && loaded && (
                <>
                  <div className="test-result ok tools-summary">
                    <CheckCircle2 size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} />
                    连接正常 · 发现 {items.length} 个工具
                    {responseTime !== null ? ` · 耗时 ${responseTime}ms` : ''}
                  </div>
                  {items.length === 0 ? (
                    <div className="tools-empty">连接正常，但该服务没有暴露任何工具</div>
                  ) : (
                    <ToolList tools={items} onTest={(t) => setTestTool(t)} />
                  )}
                </>
              )}
            </>
          )}
        </div>
        <div className="modal-foot cli-foot">
          {!testTool && (
            <button className="btn" disabled={loading} onClick={() => void load()}>
              {loading ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />} 重新测试连接
            </button>
          )}
          <button className={testTool ? 'btn' : 'btn primary'} onClick={onClose}>关闭</button>
        </div>
      </div>
    </div>
  );
}
