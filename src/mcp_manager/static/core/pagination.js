import { button, el, empty, pretty } from './dom.js';
import { route } from './navigation.js';

export const tablePageSizes = [10, 20, 50, 100];
export function renderPagination(foot, data, change, { label = '条' } = {}) {
  const page = data.page || 1,
    pageSize = data.page_size || 20;
  const pages = Math.max(1, data.total_pages || Math.ceil(data.total / pageSize));
  const setPage = (value) => change(Math.max(1, Math.min(pages, Math.trunc(value) || 1)), pageSize);
  const size = el(
    'select',
    { 'aria-label': '每页条数' },
    ...tablePageSizes.map((value) => el('option', { value }, value + ' 条/页')),
  );
  size.value = String(pageSize);
  size.onchange = () => change(1, Number(size.value));
  const previous = button('上一页', () => setPage(page - 1));
  const next = button('下一页', () => setPage(page + 1));
  previous.disabled = page <= 1;
  next.disabled = page >= pages;
  const jump = el('input', { type: 'number', min: 1, max: pages, value: page, 'aria-label': '跳转页码' });
  jump.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      setPage(jump.valueAsNumber);
    }
  });
  foot.replaceChildren(
    el('span', { class: 'total' }, '共 ' + data.total + ' ' + label),
    size,
    previous,
    el('span', {}, page + ' / ' + pages),
    next,
    jump,
    button('跳转', () => setPage(jump.valueAsNumber)),
  );
}

export function pagedList({
  items = [],
  key = 'list',
  label = '记录',
  renderItem,
  searchText = (x) => pretty(x),
  filters = [],
  pageSize = 10,
  emptyText = '暂无匹配记录',
}) {
  const params = route().params,
    read = (k) => params.get(key + '_' + k),
    state = {
      q: read('q') || '',
      page: Math.max(1, Number(read('page')) || 1),
      size: [5, 10, 20, 50].includes(Number(read('size'))) ? Number(read('size')) : pageSize,
      filter: read('filter') || '',
    };
  const root = el('div', { class: 'paged-list', 'aria-label': label + '列表' }),
    search = el('input', { type: 'search', placeholder: '搜索' + label + '…', 'aria-label': '搜索' + label });
  search.value = state.q;
  const filter = el(
    'select',
    { 'aria-label': label + '筛选' },
    el('option', { value: '' }, '全部' + label),
    ...filters.map(([id, name]) => el('option', { value: id }, name)),
  );
  filter.value = state.filter;
  const body = el('div', { class: 'list-items' }),
    foot = el('div', { class: 'pagination' }),
    form = el(
      'form',
      { class: 'toolbar' },
      search,
      filters.length ? filter : null,
      el('button', { type: 'submit' }, '搜索'),
    );
  const persist = () => {
    const r = route();
    for (const [k, v] of Object.entries(state)) r.params.set(key + '_' + k, String(v));
    history.replaceState(null, '', '#/' + r.name + '?' + r.params);
  };
  const draw = () => {
    const query = state.q.toLocaleLowerCase(),
      predicate = filters.find((x) => x[0] === state.filter)?.[2],
      matching = items.filter(
        (x) =>
          (!query || String(searchText(x)).toLocaleLowerCase().includes(query)) &&
          (!predicate || predicate(x)),
      ),
      pages = Math.max(1, Math.ceil(matching.length / state.size));
    state.page = Math.min(pages, Math.max(1, state.page));
    body.replaceChildren(
      ...matching.slice((state.page - 1) * state.size, state.page * state.size).map(renderItem),
    );
    if (!matching.length) body.append(empty(emptyText));
    const size = el(
      'select',
      { 'aria-label': label + '每页条数' },
      ...[5, 10, 20, 50].map((n) => el('option', { value: n }, n + ' 条/页')),
    );
    size.value = state.size;
    size.onchange = () => {
      state.size = Number(size.value);
      state.page = 1;
      persist();
      draw();
    };
    const prev = button('上一页', () => {
        state.page--;
        persist();
        draw();
      }),
      next = button('下一页', () => {
        state.page++;
        persist();
        draw();
      });
    prev.disabled = state.page <= 1;
    next.disabled = state.page >= pages;
    const jump = el('input', {
      type: 'number',
      min: 1,
      max: pages,
      value: state.page,
      'aria-label': label + '跳转页码',
    });
    foot.replaceChildren(
      el('span', { class: 'total', 'aria-live': 'polite' }, '共 ' + matching.length + ' 条'),
      size,
      prev,
      el('span', {}, state.page + ' / ' + pages),
      next,
      jump,
      button('跳转', () => {
        state.page = Math.min(pages, Math.max(1, Number(jump.value) || 1));
        persist();
        draw();
      }),
    );
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    state.q = search.value.trim();
    state.filter = filter.value;
    state.page = 1;
    persist();
    draw();
  };
  filter.onchange = () => form.requestSubmit();
  root.append(form, body, foot);
  draw();
  return root;
}
