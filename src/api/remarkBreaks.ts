/**
 * 单换行转 <br>（remark-breaks 的最小等价实现，不引外部依赖）。
 *
 * CommonMark 默认把单个 \n 当软换行合并成空格——「每个数字一行」这类输出会被
 * 渲染成一整行，用户会误以为模型没听指令。Kimi / WorkBuddy 的对话渲染都保留
 * 单换行，这里对 text 节点按 \n 拆出 break 节点，代码块/行内代码不受影响
 * （它们不是 text 节点）。
 */
type Node = { type: string; value?: string; children?: Node[] };

function splitText(node: Node): Node[] {
  const value = node.value || '';
  if (!value.includes('\n')) return [node];
  const parts = value.split('\n');
  const out: Node[] = [];
  parts.forEach((part, i) => {
    if (i > 0) out.push({ type: 'break' });
    // 空行不产出空 text 节点，避免渲染器多出无意义碎片
    if (part) out.push({ type: 'text', value: part });
  });
  return out;
}

function walk(node: Node): void {
  if (!Array.isArray(node.children)) return;
  const next: Node[] = [];
  for (const child of node.children) {
    if (child.type === 'text') next.push(...splitText(child));
    else { walk(child); next.push(child); }
  }
  node.children = next;
}

export default function remarkBreaks() {
  return (tree: Node) => { walk(tree); };
}