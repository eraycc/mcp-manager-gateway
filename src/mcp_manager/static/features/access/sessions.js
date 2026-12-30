import { button, date, el, empty, loading, toast } from '../../core/dom.js';
import { ask, dialog } from '../../core/forms.js';
import { allPages, api } from '../../core/http.js';
import { renderPagination } from '../../core/pagination.js';

const statusLabels = { active: '有效', expired: '已过期', revoked: '已撤销', invalidated: '已失效' };

async function batches(path, ids, action, signal) {
  let count = 0;
  for (let start = 0; start < ids.length; start += 500) {
    signal?.throwIfAborted();
    try {
      const result = await api(path, {
        method: 'POST',
        body: { action, ids: ids.slice(start, start + 500) },
      });
      count += result.count;
      if (result.current_ended) {
        document.dispatchEvent(new CustomEvent('session-expired'));
        return count;
      }
    } catch (error) {
      if (start) {
        toast('前面批次已处理 ' + count + ' 条会话，后续操作中止。请刷新后核对。', 'warning');
        error.handled = true;
      }
      throw error;
    }
  }
  return count;
}

export async function cleanupSessions(ids, signal, username) {
  const target = username ? '用户“' + username + '”' : '选中的 ' + ids.length + ' 个用户';
  const accepted = await ask(
    '是否清理' + target + '已失效的登录会话？已过期、已退出、已撤销及其他失效记录将永久删除，不可恢复。有效会话不会受影响。',
    () => true,
  );
  if (!accepted || signal?.aborted) return false;
  const count = await batches('/users/sessions/cleanup', ids, undefined, signal);
  toast('已清理 ' + count + ' 条失效会话', 'success');
  return true;
}

function clientInfo(item) {
  const agent = item.user_agent || '未记录';
  return el(
    'div',
    { class: 'login-client notranslate', translate: 'no' },
    el('strong', {}, item.ip_address || 'IP 未记录'),
    el('details', { class: 'login-agent' },
      el('summary', { title: agent }, 'UA · ' + agent),
    ),
  );
}

export function sessionDialog(user, parentSignal, opener) {
  const path = '/users/' + encodeURIComponent(user.id) + '/sessions';
  const controller = new AbortController();
  const { signal } = controller;
  const selected = new Map();
  const summary = el('div', { class: 'login-summary', 'aria-live': 'polite' });
  const toolbar = el('div', { class: 'toolbar bulk-actions login-tools' });
  const list = el('div', { class: 'session-list', tabindex: 0, role: 'region', 'aria-label': '登录会话列表' });
  const foot = el('div', { class: 'pagination' });
  const panel = el('div', { class: 'login-panel' }, summary, toolbar, list, foot);
  const popup = dialog('登录会话 · ' + user.username, panel);
  popup.classList.add('login-sessions');
  const close = () => popup.close();
  parentSignal?.addEventListener('abort', close, { once: true });
  popup.addEventListener('close', () => {
    controller.abort();
    parentSignal?.removeEventListener('abort', close);
    if (opener?.isConnected && !parentSignal?.aborted) opener.focus();
    selected.clear();
  }, { once: true });

  let data;
  const checkAll = el('input', { type: 'checkbox', 'aria-label': '选择当前页' });
  const selectedLabel = el('span', { class: 'muted', 'aria-live': 'polite' });
  const selectionActions = el('div', { class: 'actions' });

  function update() {
    selectedLabel.textContent = '已选 ' + selected.size + ' 项';
    selectionActions.replaceChildren(
      button('清空选择', () => {
        selected.clear();
        update();
      }),
      button('批量撤销', () => change('revoke')),
      button('批量删除', () => change('delete'), 'danger'),
    );
    for (const control of selectionActions.children) control.disabled = !selected.size;
    const boxes = list.querySelectorAll('input[type=checkbox]');
    let checked = 0;
    for (const box of boxes) {
      box.checked = selected.has(box.value);
      if (box.checked) checked++;
    }
    checkAll.checked = checked > 0 && checked === boxes.length;
    checkAll.indeterminate = checked > 0 && checked < boxes.length;
    for (const card of list.children) {
      card.classList.toggle('is-selected', !!card.querySelector('input:checked'));
    }
  }

  function select(item, checked) {
    if (checked) selected.set(item.id, item.current);
    else selected.delete(item.id);
  }

  checkAll.onchange = () => {
    data.items.forEach((item) => select(item, checkAll.checked));
    update();
  };

  async function selectAll() {
    panel.inert = true;
    try {
      const items = await allPages(path, { ids_only: true }, (n, total) => {
        selectedLabel.textContent = '正在选择 ' + n + ' / ' + total;
      }, signal);
      if (new Set(items.map((x) => x.id)).size !== data.total || items.length !== data.total) {
        await load();
        throw new Error('登录会话列表已更新，请重新选择。');
      }
      selected.clear();
      items.forEach((item) => select(item, true));
    } finally {
      panel.inert = false;
      update();
    }
  }

  async function change(action, item) {
    const ids = item ? [item.id] : [...selected.keys()];
    const current = item ? (item.current && item.id) : ids.find((id) => selected.get(id));
    const permanent = action === 'delete';
    const target = item ? '来自 ' + (item.ip_address || '未知 IP') + '、登录于 ' + date(item.created_at) + ' 的会话'
      : '选中的 ' + ids.length + ' 条登录会话';
    const accepted = await ask(
      '确认' + (permanent ? '永久删除' : '撤销') + '用户“' + user.username + '”' + target + '？' +
        (permanent ? '记录删除后不可恢复。' : '撤销后仍保留登录记录。') +
        '有效会话将立即失效，相关设备需要重新登录。' +
        (current ? '包含你正在使用的当前会话，确认后你也会退出控制台。' : ''),
      () => true,
    );
    if (!accepted || signal.aborted) return;
    // Finish the administrator's own session only in the last batch.
    if (current) {
      ids.splice(ids.indexOf(current), 1);
      ids.push(current);
    }
    panel.inert = true;
    try {
      const count = await batches(path + '/batch', ids, action, signal);
      if (popup.open) toast((permanent ? '已永久删除 ' : '已撤销 ') + count + ' 条会话', 'success');
    } finally {
      ids.forEach((id) => selected.delete(id));
      if (popup.open) await load();
      panel.inert = false;
    }
  }

  function sessionRow(item) {
    const box = el('input', {
      type: 'checkbox', value: item.id,
      'aria-label': '选择会话 ' + date(item.created_at) + ' ' + (item.ip_address || ''),
    });
    box.onchange = () => {
      select(item, box.checked);
      update();
    };
    const end = button('撤销会话', () => change('revoke', item));
    end.disabled = !item.active;
    return el(
      'article', { class: 'login-record' },
      el('label', { class: 'login-check' }, box),
      el('div', { class: 'login-state' },
        el('span', { class: 'badge' + (item.active ? ' good' : '') }, statusLabels[item.status] || '已失效'),
        item.current ? el('span', { class: 'badge blue' }, '当前会话') : null,
      ),
      clientInfo(item),
      el('div', { class: 'login-times' },
        el('div', {}, '登录　', date(item.created_at)),
        el('div', { class: 'muted' }, '到期　', item.expires_at ? date(item.expires_at) : '永不过期'),
      ),
      el('div', { class: 'actions' }, end, button('永久删除', () => change('delete', item), 'danger')),
    );
  }

  async function clean() {
    panel.inert = true;
    try {
      if (await cleanupSessions([user.id], signal, user.username)) {
        selected.clear();
        if (popup.open) await load();
      }
    } finally {
      panel.inert = false;
    }
  }

  async function load(page = data?.page || 1, size = data?.page_size || 20) {
    panel.setAttribute('aria-busy', 'true');
    toolbar.hidden = foot.hidden = true;
    summary.replaceChildren();
    list.replaceChildren(loading());
    try {
      data = await api(path + '?' + new URLSearchParams({ page, page_size: size }), { signal });
      if (page > Math.max(1, data.total_pages)) return await load(Math.max(1, data.total_pages), size);
      const inactive = data.total - data.active_count;
      const cleanup = button('清理失效会话', clean);
      cleanup.disabled = !inactive;
      summary.replaceChildren(
        el('div', { class: 'actions' },
          el('span', { class: 'badge good' }, '有效 ' + data.active_count),
          el('span', { class: 'badge' }, '失效 ' + inactive),
          el('span', { class: 'muted' }, '按登录时间从新到旧'),
        ),
        el('div', { class: 'actions' }, button('刷新', () => load()), cleanup),
      );
      list.replaceChildren(...(data.items.length ? data.items.map(sessionRow) : [empty('暂无登录会话')]));
      list.scrollTop = 0;
      popup.querySelector('.dialog-body').scrollTop = 0;
      toolbar.hidden = foot.hidden = !data.total;
      renderPagination(foot, data, load);
      update();
    } catch (error) {
      if (error.name === 'AbortError') return;
      list.replaceChildren(el('div', { class: 'empty' },
        el('p', { role: 'alert', class: 'error' }, error.message), button('重试', () => load(page, size))));
    } finally {
      panel.removeAttribute('aria-busy');
    }
  }

  toolbar.append(el('label', { class: 'check' }, checkAll, '本页'), selectedLabel,
    button('选择全部会话', selectAll), selectionActions);
  return load();
}
