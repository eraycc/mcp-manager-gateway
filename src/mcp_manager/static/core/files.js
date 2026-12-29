import { el, pretty } from './dom.js';
import { abortableDelay } from './http.js';

export function download(name, data) {
  const blob = new Blob([typeof data === 'string' ? data : pretty(data)], {
    type: 'application/json;charset=utf-8',
  });
  const url = URL.createObjectURL(blob);
  const a = el('a', { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
export function directDownload(path, name = '') {
  const a = el('a', { href: '/api/v1' + path, download: name });
  document.body.append(a);
  a.click();
  a.remove();
}
export async function renderFullJson(node, value, { signal } = {}) {
  signal?.throwIfAborted();
  node.setAttribute('aria-busy', 'true');
  try {
    const text =
      typeof Worker === 'undefined'
        ? pretty(value)
        : await new Promise((resolve, reject) => {
            const worker = new Worker(new URL('./json-worker.js', import.meta.url)),
              cleanup = () => {
                worker.terminate();
                signal?.removeEventListener('abort', cancel);
              },
              cancel = () => {
                cleanup();
                reject(new DOMException('Aborted', 'AbortError'));
              };
            worker.onmessage = (event) => {
              cleanup();
              resolve(event.data);
            };
            worker.onerror = (event) => {
              cleanup();
              reject(new Error(event.message || 'JSON 格式化失败'));
            };
            signal?.addEventListener('abort', cancel, { once: true });
            worker.postMessage(value);
          });
    node.replaceChildren();
    for (let offset = 0; offset < text.length; offset += 32768) {
      signal?.throwIfAborted();
      node.append(document.createTextNode(text.slice(offset, offset + 32768)));
      if (offset + 32768 < text.length) await abortableDelay(0, signal);
    }
  } finally {
    node.removeAttribute('aria-busy');
  }
}
export function previewJson(value, maxBytes = 65536) {
  const seen = new WeakSet(),
    limit = Math.max(256, Math.floor(maxBytes / 4));
  let cut = false;
  const walk = (item, budget) => {
      if (budget.left <= 0) {
        cut = true;
        return '…';
      }
      if (typeof item === 'string') {
        const text = item.slice(0, Math.max(0, budget.left));
        budget.left -= text.length;
        if (text.length < item.length) cut = true;
        return text + (text.length < item.length ? '…' : '');
      }
      if (item === null || typeof item !== 'object') {
        budget.left -= 16;
        return item;
      }
      if (seen.has(item)) return '[Circular]';
      seen.add(item);
      const output = Array.isArray(item) ? [] : {};
      for (const [key, child] of Object.entries(item)) {
        budget.left -= key.length + 8;
        if (budget.left <= 0) {
          cut = true;
          if (!Array.isArray(output)) output._truncated = true;
          break;
        }
        output[key] = walk(child, budget);
      }
      return output;
    },
    text = pretty(walk(value, { left: limit }));
  const encoded = new TextEncoder().encode(text);
  if (encoded.length <= maxBytes) return { text, truncated: cut };
  return { text: new TextDecoder().decode(encoded.slice(0, maxBytes - 3)) + '…', truncated: true };
}
