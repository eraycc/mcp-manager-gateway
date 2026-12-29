import { toast } from './dom.js';

// LAN HTTP may not expose the asynchronous Clipboard API.
export async function copyMcpValue(node, label) {
  try {
    await navigator.clipboard.writeText(node.textContent);
    toast('已复制' + label);
  } catch {
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    toast('已选中' + label + '，请手动复制', 'info');
  }
}
