import { button, el, loading } from '../../core/dom.js';
import { check, field, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';

export async function grants(value = {}, signal) {
  const mode = selectField('服务范围', value.scope_mode || 'selected', [
      ['selected', '仅指定服务'],
      ['all', '全部获授权服务（含未来新增）'],
    ]),
    selected = new Set(value.mcp_ids || []);
  const search = field('搜索授权服务', '', 'search'),
    protocol = selectField('授权协议筛选', '', [
      ['', '全部协议'],
      ...['stdio', 'streamable-http', 'sse', 'rest'].map((x) => [x, x]),
    ]),
    list = el('div', { class: 'grant-list' }),
    count = el('div', { class: 'grant-count muted', 'aria-live': 'polite' }),
    pager = el('div', { class: 'pagination' });
  let items = [],
    page = 1,
    total = 0,
    epoch = 0,
    timer;
  const renderList = () => {
    count.textContent = '已选 ' + selected.size + ' 个 · 匹配 ' + total + ' 个';
    list.replaceChildren(
      ...items.map((x) => {
        const c = check(x.name + ' · ' + x.transport, selected.has(x.id));
        c.input.addEventListener('change', () => {
          c.input.checked ? selected.add(x.id) : selected.delete(x.id);
          renderList();
        });
        return c.node;
      }),
    );
    if (!items.length) list.append(el('span', { class: 'muted' }, '暂无匹配服务。'));
    pager.replaceChildren();
    const previous = button('上一页', () => {
        page--;
        load();
      }),
      next = button('下一页', () => {
        page++;
        load();
      });
    previous.disabled = page <= 1;
    next.disabled = page * 50 >= total;
    pager.append(
      el('span', { class: 'total' }, '第 ' + page + ' / ' + Math.max(1, Math.ceil(total / 50)) + ' 页'),
      previous,
      next,
    );
  };
  const load = async () => {
    const request = ++epoch,
      listQuery = new URLSearchParams({ page: String(page), page_size: '50', q: search.input.value.trim() });
    if (protocol.input.value) listQuery.set('transport', protocol.input.value);
    list.replaceChildren(loading('正在加载服务摘要…'));
    const result = await api('/mcps?' + listQuery, { signal });
    if (request !== epoch) return;
    items = result.items || [];
    total = result.total || 0;
    renderList();
  };
  const choosePage = () => {
    mode.input.value = 'selected';
    items.forEach((x) => selected.add(x.id));
    toggle();
    renderList();
  };
  const controls = el(
    'div',
    { class: 'stack' },
    el('div', { class: 'form-grid' }, search.node, protocol.node),
    count,
    el(
      'div',
      { class: 'actions' },
      button('选择当前页', choosePage),
      button('清空选择', () => {
        selected.clear();
        mode.input.value = 'selected';
        toggle();
        renderList();
      }),
    ),
    list,
    pager,
  );
  const toggle = () => (controls.hidden = mode.input.value === 'all');
  mode.input.onchange = toggle;
  search.input.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      page = 1;
      load();
    }, 250);
  };
  protocol.input.onchange = () => {
    page = 1;
    load();
  };
  toggle();
  await load();
  return {
    node: el('div', { class: 'stack grant-selector' }, mode.node, controls),
    value: () => ({ scope_mode: mode.input.value, mcp_ids: [...selected] }),
  };
}
