import { button, el, run, toast } from '../../core/dom.js';
import { formDialog } from '../../core/forms.js';
import { api } from '../../core/http.js';

export function batchSelection({ grants, bar, selectAll, rows, reload }) {
  const selected = new Map();
  const unit = grants ? '条授权记录' : '个客户端';
  const path = grants ? '/oauth-mcp-grants/' : '/oauth-mcp-clients/';
  function change(remove) {
    const action = remove ? '删除' : '禁用';
    const entries = [...selected.entries()];
    const names = entries
      .slice(0, 5)
      .map(([, name]) => name)
      .join('、');
    formDialog(
      '批量' + action + (grants ? '授权记录' : '客户端'),
      [
        el(
          'p',
          {},
          '将' +
            action +
            ' ' +
            entries.length +
            ' ' +
            unit +
            '，包括 ' +
            names +
            (entries.length > 5 ? ' 等' : ''),
        ),
        el(
          'p',
          { class: 'notice' },
          grants
            ? '已授权的会先解绑再删除记录，不影响已注册客户端。'
            : '相关授权将立即撤销。禁用可阻止重连，删除的 DCR 客户端可重新注册。',
        ),
      ],
      async () => {
        let failed = 0;
        for (const [id] of entries) {
          try {
            await api(
              path + id,
              remove ? { method: 'DELETE' } : { method: 'PATCH', body: { disabled: true } },
            );
            selected.delete(id);
          } catch {
            failed++;
          }
        }
        sync();
        await reload();
        toast(
          failed
            ? '成功 ' + (entries.length - failed) + ' 条，失败 ' + failed + ' 条，失败项仍保持选中'
            : '已批量' + action,
          failed ? 'warning' : 'success',
        );
      },
      { saveLabel: '确认' + action },
    );
  }
  function sync() {
    const page = rows(),
      count = page.filter((row) => selected.has(row.id)).length;
    selectAll.checked = page.length > 0 && count === page.length;
    selectAll.indeterminate = count > 0 && count < page.length;
    bar.hidden = !selected.size;
    bar.replaceChildren(
      el('span', {}, '已选 ' + selected.size + ' ' + unit),
      ...(grants ? [] : [button('批量禁用', () => change(false))]),
      button(grants ? '批量删除记录' : '批量删除', () => change(true), 'danger'),
      button('清空选择', () => {
        selected.clear();
        sync();
        return reload();
      }),
    );
  }
  const set = (row, on) => (on ? selected.set(row.id, row.client_name) : selected.delete(row.id));
  return {
    sync,
    has: (id) => selected.has(id),
    delete: (id) => {
      selected.delete(id);
      sync();
    },
    toggle: (row, on) => {
      set(row, on);
      sync();
    },
    togglePage: (on) => {
      for (const row of rows()) set(row, on);
      sync();
      run(reload);
    },
  };
}
