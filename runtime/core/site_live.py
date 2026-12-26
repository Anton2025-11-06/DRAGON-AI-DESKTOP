# -*- coding: utf-8 -*-
"""HTML 交付物实时预览的注入脚本（对齐 WorkBuddy HTML 实时预览的增量刷新）。

前端 iframe 打开 ``/workspace/site/<相对路径>?dragonLive=1`` 时，本模块把下面的
客户端脚本注入到 ``</body>`` 前：

- iframe 就绪后向父窗口 post ``dragon-html-ready``；
- 父窗口每次读到新文件内容，post ``{type:'dragon-html-update', html}``；
- 脚本用 DOMParser 解析新文档，递归 morph 现有 DOM（保留输入值、焦点、滚动位置），
  避免整页重载造成的闪烁与交互状态丢失；
- 若 ``<script>`` 集合发生变化，不能靠 patch 生效，回 ``dragon-html-need-reload``
  让父窗口带新版本号整页重载（父侧做防抖，流式写脚本时不会反复闪）。
"""
from __future__ import annotations

LIVE_CLIENT_JS = r"""
(function () {
  if (window.__dragonLive) return;
  window.__dragonLive = true;
  var pendingHtml = null;
  var applying = false;

  function post(msg) {
    try {
      if (window.parent && window.parent !== window) window.parent.postMessage(msg, '*');
    } catch (e) { /* 父窗口已关闭 */ }
  }

  function scriptSignature(doc) {
    var list = doc.querySelectorAll('script');
    var parts = [];
    for (var i = 0; i < list.length; i++) {
      var s = list[i];
      if (s.getAttribute && s.getAttribute('data-dragon-live') === '1') continue;
      parts.push((s.getAttribute('src') || '') + '|' + (s.getAttribute('type') || '') + '|' + (s.textContent || ''));
    }
    return parts.join('\n/*--*/\n');
  }

  function pathOf(node) {
    var path = [];
    while (node && node !== document.documentElement) {
      var parent = node.parentNode;
      if (!parent) break;
      var idx = 0;
      for (var sib = parent.firstChild; sib && sib !== node; sib = sib.nextSibling) idx++;
      path.unshift(idx);
      node = parent;
    }
    return path;
  }

  function byPath(root, path) {
    var node = root;
    for (var i = 0; i < path.length && node; i++) node = node.childNodes[path[i]];
    return node || null;
  }

  function isStateful(el) {
    var tag = (el.tagName || '').toUpperCase();
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
  }

  function morphNode(from, to) {
    if (!from || !to) return;
    if (from.nodeType !== to.nodeType) {
      if (from.parentNode) from.parentNode.replaceChild(document.importNode(to, true), from);
      return;
    }
    if (from.nodeType === 3 || from.nodeType === 8) {
      if (from.nodeValue !== to.nodeValue) from.nodeValue = to.nodeValue;
      return;
    }
    if (from.nodeType !== 1) return;
    var tag = from.nodeName.toUpperCase();
    if (tag === 'SCRIPT') return;
    if (tag !== to.nodeName.toUpperCase()) {
      if (from.parentNode) from.parentNode.replaceChild(document.importNode(to, true), from);
      return;
    }
    var stateful = isStateful(from);
    var i, a;
    for (i = from.attributes.length - 1; i >= 0; i--) {
      a = from.attributes[i];
      if (!to.hasAttribute(a.name)) {
        try { from.removeAttribute(a.name); } catch (e) {}
      }
    }
    for (i = 0; i < to.attributes.length; i++) {
      a = to.attributes[i];
      if (stateful && (a.name === 'value' || a.name === 'checked' || a.name === 'selected')
          && from.getAttribute(a.name) !== a.value) {
        continue; // 用户已经改过的表单状态不被旧文档覆盖
      }
      if (from.getAttribute(a.name) !== a.value) {
        try { from.setAttribute(a.name, a.value); } catch (e) {}
      }
    }
    var fc = Array.prototype.slice.call(from.childNodes);
    var tc = Array.prototype.slice.call(to.childNodes);
    var n = Math.max(fc.length, tc.length);
    for (i = 0; i < n; i++) {
      var f = fc[i], t = tc[i];
      if (!t) {
        if (!f) continue;
        if (f.nodeType === 1 && f.nodeName.toUpperCase() === 'SCRIPT') continue;
        from.removeChild(f);
      } else if (!f) {
        if (t.nodeType === 1 && t.nodeName.toUpperCase() === 'SCRIPT') continue;
        from.appendChild(document.importNode(t, true));
      } else if (f.nodeType === 1 && t.nodeType === 1
          && (f.nodeName.toUpperCase() === 'SCRIPT' || t.nodeName.toUpperCase() === 'SCRIPT')) {
        continue;
      } else {
        morphNode(f, t);
      }
    }
  }

  function applyHtml(html) {
    if (typeof html !== 'string') return;
    var parsed = new DOMParser().parseFromString(html, 'text/html');
    if (parsed.documentElement && scriptSignature(parsed) !== scriptSignature(document)) {
      post({ type: 'dragon-html-need-reload' });
      return;
    }
    var active = document.activeElement;
    var isForm = !!(active && active !== document.body && isStateful(active));
    var focusPath = isForm ? pathOf(active) : null;
    var selStart = null, selEnd = null;
    try {
      if (isForm && typeof active.selectionStart === 'number') {
        selStart = active.selectionStart;
        selEnd = active.selectionEnd;
      }
    } catch (e) {}
    var scrollX = window.scrollX, scrollY = window.scrollY;

    if (parsed.documentElement) morphNode(document.documentElement, parsed.documentElement);
    if (parsed.title && parsed.title !== document.title) document.title = parsed.title;

    if (focusPath) {
      var el = byPath(document.documentElement, focusPath);
      if (el && el.focus) {
        try {
          el.focus({ preventScroll: true });
          if (selStart != null && typeof el.setSelectionRange === 'function') {
            el.setSelectionRange(selStart, selEnd);
          }
        } catch (e2) {}
      }
    }
    try { window.scrollTo(scrollX, scrollY); } catch (e3) {}
    post({ type: 'dragon-html-patched' });
  }

  window.addEventListener('message', function (ev) {
    var data = ev.data;
    if (!data || data.type !== 'dragon-html-update' || typeof data.html !== 'string') return;
    if (applying) { pendingHtml = data.html; return; }
    applying = true;
    try {
      applyHtml(data.html);
    } catch (e) {
      post({ type: 'dragon-html-need-reload' });
    }
    applying = false;
    if (pendingHtml !== null) {
      var next = pendingHtml;
      pendingHtml = null;
      try { applyHtml(next); } catch (e2) { post({ type: 'dragon-html-need-reload' }); }
    }
  });

  post({ type: 'dragon-html-ready' });
})();
"""


def inject_live(html: str) -> str:
    """把实时客户端脚本注入 HTML：放在最后一个 </body> 前，没有则追加到末尾。"""
    script = f'<script data-dragon-live="1">{LIVE_CLIENT_JS}</script>'
    idx = html.lower().rfind("</body>")
    if idx >= 0:
        return html[:idx] + script + html[idx:]
    return html + script
