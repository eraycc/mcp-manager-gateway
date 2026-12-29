import { badge, button, el, empty, loading } from '../../core/dom.js';
import { api } from '../../core/http.js';
import { route } from '../../core/navigation.js';
import { renderPagination, tablePageSizes } from '../../core/pagination.js';
import { credentialDialog, credentialStateLabel, oauthDialog } from '../services/credentials.js';
import { capabilitySummary, serviceDescription, serviceName } from '../services/presentation.js';
import { createServiceOrder } from '../services/service-order.js';
import { mcpTools } from '../services/tools.js';

function credentialServiceActions(service, state, refresh) {
  const personal = state.required && state.isolation === 'user',
    actions = [];
  if (
    personal &&
    (['bearer', 'basic', 'api_key'].includes(state.auth_type) ||
      (state.auth_type === 'oauth' && state.config_isolation === 'user'))
  ) {
    actions.push(
      button(state.auth_type === 'oauth' ? 'OAuth 配置' : '配置凭据', () =>
        credentialDialog(service, refresh),
      ),
    );
  }
  if (personal && state.auth_type === 'oauth' && state.action !== 'configure_oauth')
    actions.push(button('授权', () => oauthDialog(service, false, refresh, 'profile')));
  return actions;
}
export async function credentialServices(signal, refresh) {
  const params = route().params,
    selectedSize = Number(params.get('services_size'));
  let page = Math.max(1, Math.trunc(Number(params.get('services_page'))) || 1);
  let size = tablePageSizes.includes(selectedSize) ? selectedSize : 20;
  let query = params.get('services_q') || '',
    epoch = 0;
  const body = el('div', {
    class: 'list-items table-scroll',
    tabindex: 0,
    role: 'region',
    'aria-label': '横向滚动',
  });
  const foot = el('div', { class: 'pagination' });
  const search = el('input', {
    type: 'search',
    value: query,
    placeholder: '搜索可访问服务…',
    'aria-label': '搜索服务',
  });
  const form = el('form', { class: 'toolbar' }, search, el('button', { type: 'submit' }, '搜索'));
  const section = el(
    'section',
    { class: 'card profile-service-list', 'aria-label': '服务列表' },
    el('h2', {}, '可访问的服务'),
    form,
    body,
    foot,
  );
  const rowOrder = createServiceOrder('/me/mcp-order', signal);

  function selectPage(nextPage, nextSize) {
    page = nextPage;
    size = nextSize;
    const current = route().params;
    current.set('services_page', String(page));
    current.set('services_size', String(size));
    if (query) current.set('services_q', query);
    else current.delete('services_q');
    history.replaceState(history.state, '', '#/profile?' + current);
    return load();
  }

  async function load(keepRows = false) {
    const request = ++epoch,
      filters = new URLSearchParams({
        page,
        page_size: size,
        q: query,
        order: 'personal',
        enabled_only: 'true',
      });
    if (!keepRows) {
      body.replaceChildren(loading('正在加载服务与凭据状态…'));
      foot.replaceChildren();
    }
    try {
      const result = await api('/mcps?' + filters, { signal }),
        services = result.items || [];
      if (request !== epoch || signal?.aborted) return;
      const lastPage = Math.max(1, result.total_pages || 1);
      if (page > lastPage) return selectPage(lastPage, size);
      const statuses = services.length
        ? await api('/mcps/credentials/status-batch', {
            method: 'POST',
            body: { ids: services.map((item) => item.id) },
            signal,
          })
        : { items: [] };
      if (request !== epoch || signal?.aborted) return;
      const byId = new Map(statuses.items.map((item) => [item.id, item]));
      const rows = services.map((service) => {
        const state = byId.get(service.id) || {};
        return el(
          'tr',
          { class: 'credential-service', 'data-row-id': service.id },
          el('td', {}, rowOrder.controls(service, result.order_total)),
          el(
            'td',
            { class: 'credential-service-info' },
            el(
              'div',
              { class: 'credential-service-name' },
              serviceName(service),
              state.required ? badge(credentialStateLabel(state.state)) : null,
            ),
            service.description ? serviceDescription(service) : null,
          ),
          el('td', {}, capabilitySummary(service)),
          el('td', {}, badge(service.transport)),
          el(
            'td',
            {},
            el(
              'div',
              { class: 'actions' },
              button('查看能力', () => mcpTools(service, false)),
              credentialServiceActions(service, state, refresh),
            ),
          ),
        );
      });
      body.replaceChildren(
        rows.length
          ? el('table', { 'aria-label': '可访问的服务' }, el('tbody', {}, rows))
          : empty('暂无匹配的服务；尚未获授权时请联系管理员。'),
      );
      renderPagination(foot, result, selectPage, { label: '个服务' });
    } catch (error) {
      if (error.name !== 'AbortError' && request === epoch)
        body.replaceChildren(el('div', { class: 'error', role: 'alert' }, error.message));
    }
  }

  rowOrder.bind(body, () => load(true));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    query = search.value.trim();
    selectPage(1, size);
  });
  await load();
  return section;
}
