import { button, el, loading } from './dom.js';
import { tabPanels } from './navigation.js';

// Each mounted tab group owns its pending loads and drafts, including nested groups.
export function lazyTabPanels(entries, { signal, onChange, ...options }) {
  const tabs = new Map();
  const panels = entries.map(([id, name, create, { refresh = false } = {}]) => {
    const panel = el('div');
    tabs.set(id, { panel, create, refresh });
    return [id, name, panel];
  });
  let current;
  async function open(id) {
    if (signal.aborted) return;
    const tab = tabs.get(id);
    if (id !== current && tab.refresh) tab.ready = false;
    current = id;
    const { panel } = tab;
    onChange?.(id, tab.ready ? panel : null);
    if (tab.ready || tab.pending) return;
    tab.pending = true;
    panel.setAttribute('aria-busy', 'true');
    panel.replaceChildren(loading());
    try {
      const content = await tab.create();
      if (signal.aborted) return;
      panel.replaceChildren(content);
      tab.ready = true;
      if (current === id) onChange?.(id, panel);
    } catch (error) {
      if (signal.aborted) return;
      if (error.status === 401) {
        location.reload();
        return;
      }
      panel.replaceChildren(
        el('p', { class: 'error', role: 'alert' }, error.message || '加载失败'),
        button('重新加载', () => open(id)),
      );
    } finally {
      tab.pending = false;
      panel.removeAttribute('aria-busy');
    }
  }
  return tabPanels(panels, { ...options, onChange: open });
}
