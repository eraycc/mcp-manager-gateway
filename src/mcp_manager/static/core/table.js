import { button, el, empty, loading, pretty } from './dom.js';
import { selectField } from './forms.js';
import { allPages, api } from './http.js';
import { navigate, route } from './navigation.js';
import { renderPagination } from './pagination.js';

let tableSelectionKey = null,
  tableSelected = new Set();
export function resetTableSelection() {
  tableSelectionKey = null;
  tableSelected = new Set();
}
function selectedFor(path, params) {
  const filters = new URLSearchParams(
    [...params].filter(([key, value]) => !['page', 'page_size'].includes(key) && value !== ''),
  );
  filters.sort();
  const key = route().name + ':' + path + '?' + filters;
  if (key !== tableSelectionKey) {
    resetTableSelection();
    tableSelectionKey = key;
  }
  return tableSelected;
}
export async function tablePage(
  main,
  {
    name,
    path,
    columns,
    filters = [],
    actions = [],
    rowActions,
    bulk,
    rowOrder,
    signal,
    pollInterval = 10000,
    pollEnabled = () => true,
    onData = () => {},
    onPollError = () => {},
    pruneSelection = false,
  },
) {
  const r = route(),
    params = r.params;
  const selected = selectedFor(path, params);
  let data;
  const toolbar = el('form', { class: 'toolbar' });
  const search = el('input', { type: 'search', placeholder: '搜索名称、关键词…', 'aria-label': '搜索' });
  search.value = params.get('q') || '';
  toolbar.append(search);
  const filterInputs = [];
  for (const [key, label, options] of filters) {
    const f = selectField(label, params.get(key) || '', [['', '全部' + label], ...options]);
    f.input.setAttribute('aria-label', label);
    toolbar.append(f.input);
    filterInputs.push([key, f.input]);
  }
  toolbar.append(el('button', { type: 'submit' }, '搜索'), ...actions);
  toolbar.addEventListener('submit', (e) => {
    e.preventDefault();
    const p = new URLSearchParams(params);
    p.set('q', search.value);
    p.set('page', '1');
    for (const [k, v] of filterInputs) {
      if (v.value) p.set(k, v.value);
      else p.delete(k);
    }
    navigate(r.name, p);
  });
  const selectedLabel = el(
      'span',
      { class: 'muted', 'aria-live': 'polite' },
      '已选 ' + selected.size + ' 项',
    ),
    bulkbar = el('div', { class: 'toolbar bulk-actions' }, selectedLabel),
    wrap = el('div', {
      class: 'table-scroll',
      ...(rowOrder ? { tabindex: 0, role: 'region', 'aria-label': '横向滚动' } : {}),
    }),
    foot = el('div', { class: 'pagination' });
  const update = () => {
    selectedLabel.textContent = '已选 ' + selected.size + ' 项';
    const box = wrap.querySelector('thead input');
    if (box) {
      const count = (data?.items || []).filter((x) => selected.has(x.id)).length;
      box.checked = !!data?.items?.length && count === data.items.length;
      box.indeterminate = count > 0 && count < data.items.length;
    }
  };
  if (bulk)
    bulkbar.append(
      button('选择全部筛选结果', async () => {
        try {
          const items = await allPages(
            path,
            Object.fromEntries(params),
            (n, total) => (selectedLabel.textContent = '正在选择 ' + n + ' / ' + total),
            signal,
          );
          signal?.throwIfAborted();
          items.forEach((x) => selected.add(x.id));
          draw();
        } finally {
          update();
        }
      }),
      button('清空选择', () => {
        selected.clear();
        update();
        draw();
      }),
      ...bulk.map(([text, action, options = {}]) =>
        button(text, async () => {
          if (!selected.size) throw new Error('请先选择记录');
          const result = await action([...selected]);
          if (result === false || options.reload === false) return;
          selected.clear();
          update();
          if (!signal?.aborted && main.isConnected) await load();
        }),
      ),
    );
  main.append(
    el(
      'section',
      { class: rowOrder ? 'card table-card service-table' : 'card table-card' },
      toolbar,
      bulk ? bulkbar : null,
      wrap,
      foot,
    ),
  );
  const makeCell = (row, [label, render]) =>
    el(
      'td',
      rowOrder ? { 'data-column': label } : {},
      typeof render === 'function' ? render(row) : (row[render] ?? '—'),
    );
  const makeRow = (row) => {
    const cb = el('input', {
      type: 'checkbox',
      'aria-label': '选择 ' + (row.name || row.username || row.id),
      checked: selected.has(row.id),
    });
    cb.addEventListener('change', () => {
      cb.checked ? selected.add(row.id) : selected.delete(row.id);
      update();
    });
    return el(
      'tr',
      { 'data-row-id': row.id },
      bulk ? el('td', {}, cb) : null,
      ...columns.map((column) => makeCell(row, column)),
      rowActions ? el('td', {}, el('div', { class: 'actions' }, rowActions(row))) : null,
    );
  };
  const go = (page, size) => {
    const p = new URLSearchParams(params);
    p.set('page', String(page));
    if (size !== Number(params.get('page_size') || 20)) p.set('page_size', String(size));
    navigate(r.name, p);
  };
  const drawPager = () =>
    renderPagination(
      foot,
      {
        ...data,
        page: Number(params.get('page') || 1),
        page_size: Number(params.get('page_size') || data.page_size || 20),
      },
      go,
    );
  const draw = () => {
    update();
    wrap.replaceChildren();
    foot.replaceChildren();
    if (!data.items?.length) {
      wrap.append(
        empty(
          data.total > 0
            ? '当前页暂无记录，请返回有效页继续查看。'
            : '没有匹配记录，调整筛选条件或创建第一条记录。',
        ),
      );
      foot.append(el('span', { class: 'total' }, '共 ' + (data.total ?? 0) + ' 条'));
      if (data.total > 0) {
        const page = Number(params.get('page') || 1),
          target = Math.max(
            1,
            Math.min(page, data.total_pages || Math.ceil(data.total / (data.page_size || 20))),
          );
        foot.append(
          button('返回第 ' + target + ' 页', () =>
            target === page ? load() : go(target, Number(params.get('page_size') || 20)),
          ),
        );
      }
      return;
    }
    const pageCheck = el('input', {
      type: 'checkbox',
      'aria-label': '选择当前页',
      checked: data.items.every((x) => selected.has(x.id)),
    });
    pageCheck.addEventListener('change', () => {
      data.items.forEach((x) => (pageCheck.checked ? selected.add(x.id) : selected.delete(x.id)));
      update();
      draw();
    });
    const table = el(
      'table',
      {},
      el(
        'thead',
        {},
        el(
          'tr',
          {},
          bulk ? el('th', {}, pageCheck) : null,
          ...columns.map((c) => el('th', {}, c[0])),
          rowActions ? el('th', {}, '操作') : null,
        ),
      ),
      el('tbody', {}, data.items.map(makeRow)),
    );
    wrap.append(table);
    update();
    drawPager();
  };
  const accept = (next) => {
    if (pruneSelection && Array.isArray(next.visible_ids)) {
      const live = new Set(next.visible_ids);
      for (const id of selected) if (!live.has(id)) selected.delete(id);
    }
    onData(next);
  };
  let stopped = false,
    retryAfter = 0,
    failures = 0,
    loadingData = false,
    polling = false,
    pollFinished = Promise.resolve(),
    finishPoll = () => {};
  const load = async (keepRows = false) => {
    if (loadingData || signal?.aborted) return;
    loadingData = true;
    try {
      if (polling) await pollFinished;
      signal?.throwIfAborted();
      if (!keepRows) {
        foot.replaceChildren();
        wrap.replaceChildren(loading());
      }
      data = await api(path + '?' + params, { signal });
      accept(data);
      onPollError(null);
      draw();
    } catch (e) {
      if (e.name === 'AbortError') return;
      if ([401, 403].includes(e.status)) {
        resetTableSelection();
        stopped = true;
        throw e;
      }
      wrap.replaceChildren(
        el('div', { class: 'empty' }, el('p', { class: 'error' }, e.message), button('重试', load)),
      );
    } finally {
      loadingData = false;
    }
  };
  rowOrder?.bind(wrap, () => load(true));
  await load();
  const silent = async () => {
    if (
      stopped ||
      loadingData ||
      polling ||
      !pollEnabled() ||
      rowOrder?.busy ||
      Date.now() < retryAfter ||
      document.hidden ||
      signal?.aborted ||
      !main.isConnected
    )
      return;
    polling = true;
    pollFinished = new Promise((resolve) => {
      finishPoll = resolve;
    });
    try {
      const next = await api(path + '?' + params, { signal });
      if (rowOrder?.busy) return;
      failures = 0;
      retryAfter = 0;
      delete main.dataset.refreshError;
      accept(next);
      onPollError(null);
      if (pretty(next) === pretty(data)) return;
      const pagerChanged = next.total !== data?.total || next.total_pages !== data?.total_pages;
      const orderTotalChanged = next.order_total !== data?.order_total;
      const previous = new Map((data?.items || []).map((x) => [String(x.id), x]));
      const tbody = wrap.querySelector('tbody');
      if (!tbody || !next.items?.length) {
        data = next;
        draw();
        return;
      }
      const nodes = new Map([...tbody.children].map((n) => [n.dataset.rowId, n]));
      let position = 0;
      for (const fresh of next.items || []) {
        const id = String(fresh.id),
          before = previous.get(id),
          node = nodes.get(id);
        if (node) {
          if (orderTotalChanged || pretty(before) !== pretty(fresh)) {
            Object.assign(before, fresh);
            columns.forEach((column, i) => {
              const cell = node.children[i + (bulk ? 1 : 0)],
                candidate = makeCell(before, column);
              if (!cell.isEqualNode(candidate)) cell.replaceChildren(...candidate.childNodes);
            });
          }
          if (tbody.children[position] !== node) tbody.insertBefore(node, tbody.children[position] || null);
          position++;
          nodes.delete(id);
        } else {
          tbody.insertBefore(makeRow(fresh), tbody.children[position] || null);
          position++;
        }
      }
      for (const node of nodes.values()) node.remove();
      data = { ...next, items: (next.items || []).map((x) => previous.get(String(x.id)) || x) };
      if (pagerChanged) drawPager();
      update();
    } catch (e) {
      if (e.name !== 'AbortError') {
        main.dataset.refreshError = e.message;
        onPollError(e);
        if ([401, 403].includes(e.status)) {
          resetTableSelection();
          stopped = true;
          clearInterval(timer);
          if (e.status === 401) document.dispatchEvent(new CustomEvent('session-expired'));
        } else {
          retryAfter = Date.now() + Math.min(120000, 10000 * 2 ** failures++);
        }
      }
    } finally {
      polling = false;
      finishPoll();
    }
  };
  const timer = setInterval(silent, Math.max(1000, pollInterval));
  signal?.addEventListener('abort', () => clearInterval(timer), { once: true });
  return load;
}

export function enableTableDragging() {
  let drag = null,
    suppress = null;
  document.addEventListener('pointerdown', (e) => {
    if (
      e.pointerType !== 'mouse' ||
      e.button !== 0 ||
      e.target.closest(
        'button:not([data-table-drag-start]),a,input,select,textarea,label,[contenteditable],[role="button"],[data-service-sort-handle]',
      )
    )
      return;
    const node = e.target.closest('.table-scroll, .tabs[data-scroll-tabs]');
    if (!node || node.scrollWidth <= node.clientWidth) return;
    drag = { node, id: e.pointerId, x: e.clientX, y: e.clientY, left: node.scrollLeft, active: false };
    suppress = null;
  });
  document.addEventListener(
    'pointermove',
    (e) => {
      if (!drag || e.pointerId !== drag.id) return;
      const dx = e.clientX - drag.x,
        dy = e.clientY - drag.y;
      if (!drag.active) {
        if (Math.abs(dx) < 6) return;
        if (Math.abs(dy) > Math.abs(dx)) {
          drag = null;
          return;
        }
        drag.active = true;
        drag.node.setPointerCapture(e.pointerId);
        drag.node.classList.add('dragging');
        getSelection()?.removeAllRanges();
      }
      e.preventDefault();
      drag.node.scrollLeft = drag.left - dx;
    },
    { passive: false },
  );
  const end = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const { node, id, active } = drag;
    drag = null;
    node.classList.remove('dragging');
    if (node.hasPointerCapture(id)) node.releasePointerCapture(id);
    if (active) {
      suppress = node;
      setTimeout(() => (suppress = null), 0);
    }
  };
  document.addEventListener('pointerup', end);
  document.addEventListener('pointercancel', end);
  document.addEventListener(
    'click',
    (e) => {
      if (suppress && suppress.contains(e.target)) {
        e.preventDefault();
        e.stopImmediatePropagation();
        suppress = null;
      }
    },
    true,
  );
}
