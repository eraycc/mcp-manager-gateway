import { $, button, el, loading, run, toast } from './core/dom.js';
import { api } from './core/http.js';
import { navigate, route } from './core/navigation.js';
import { enableTableDragging, resetTableSelection } from './core/table.js';
import { createTokenActions } from './features/access/tokens.js';
import { showAuth } from './features/identity/auth.js';
import { onboarding } from './features/identity/identity-login.js';
import { consent } from './features/oauth/oauth-consent.js';
import { initializeNavigation, shell } from './shell/layout.js';
import { pages, resolvePage } from './shell/routes.js';
import { initializeTheme } from './shell/shell-controls.js';
import {
  DEFAULT_TRANSLATION_CONFIG,
  applyTranslation,
  disableTranslation,
  normalizeTranslationConfig,
  preferredTranslationTarget,
} from './shell/translation.js';
import {
  cacheUpdateState,
  maybeNotifyUpdate,
  readCachedUpdateState,
  syncUpdateNotifications,
} from './shell/update-ui.js';

let me,
  bootstrap,
  abort,
  updateState,
  selectionPage,
  translationConfig = normalizeTranslationConfig(DEFAULT_TRANSLATION_CONFIG);

const admin = () => me?.role === 'admin';
const refresh = () => render();
let updateRequest = 0;
async function refreshUpdateState(path = '/update-status', options = {}) {
  const request = ++updateRequest,
    next = await api(path, options);
  if (request === updateRequest) {
    updateState = next;
    cacheUpdateState(next);
    syncUpdateNotifications(next.notification_count, next);
  }
  return next;
}
async function activateSessionPlugins() {
  if (translationConfig.enabled) {
    const applied = await applyTranslation(translationConfig, preferredTranslationTarget(translationConfig));
    applied.warnings.forEach((message) => toast(message, 'warning'));
  }
  const next = await refreshUpdateState();
  if (updateState === next && next.auto_check_enabled) maybeNotifyUpdate(next);
}
async function openSession() {
  if (route().name === 'oauth-consent') return render();
  updateState = readCachedUpdateState();
  translationConfig = normalizeTranslationConfig(await api('/translation/settings'));
  await render();
  run(activateSessionPlugins);
}
function auth(register = false) {
  resetTableSelection();
  selectionPage = null;
  showAuth(bootstrap, register, auth, async (user) => {
    me = user;
    await openSession();
  });
}
async function applySettings(payload) {
  bootstrap.title = payload.title;
  const previousTranslation = translationConfig;
  translationConfig = normalizeTranslationConfig(payload.translation_config);
  if (!translationConfig.enabled && previousTranslation.enabled)
    await disableTranslation(previousTranslation);
  await refresh();
  if (translationConfig.enabled) {
    const applied = await applyTranslation(translationConfig, preferredTranslationTarget(translationConfig));
    applied.warnings.forEach((message) => toast(message, 'warning'));
  }
}
async function logout() {
  await api('/auth/logout', { method: 'POST' });
  me = null;
  await start();
}
async function render(preferredToken) {
  abort?.abort();
  abort = new AbortController();
  if (!me) return;
  const { signal } = abort;
  const current = route().name;
  const isAdmin = admin();
  const context = {
    me,
    isAdmin,
    refresh,
    render,
    setUser: (user) => {
      me = user;
    },
    applySettings,
    updateState,
    refreshUpdateState,
  };
  if (current === 'oauth-consent') {
    const main = el('section', {
      id: 'main',
      class: 'card stack notranslate oauth-consent',
      translate: 'no',
    });
    $('#app').replaceChildren(el('div', { class: 'auth' }, main));
    try {
      await consent(main, () => createTokenActions(context).tokenEditor(), signal, preferredToken);
    } catch (e) {
      if (e.status !== 401)
        main.append(el('p', { class: 'error' }, '授权请求无效或已过期，请从客户端重新发起。'));
    }
    return;
  }
  if (selectionPage !== current) {
    resetTableSelection();
    selectionPage = current;
  }
  const page = resolvePage(current, isAdmin);
  if (!page) {
    navigate('dashboard');
    return;
  }
  const main = shell({
    me,
    isAdmin,
    siteTitle: bootstrap.title,
    translationConfig,
    refresh,
    onLogout: logout,
    updateState,
    pages: pages.filter((p) => !p.adminOnly || isAdmin),
    current: page,
  });
  const spinner = loading();
  main.append(spinner);
  try {
    await page.mount(main, signal, context);
  } catch (e) {
    if (e.name === 'AbortError') return;
    if (e.status === 401) {
      me = null;
      auth();
      return;
    }
    main.append(
      el(
        'div',
        { class: 'card stack' },
        el('div', { class: 'error', role: 'alert' }, e.message),
        button('重试', refresh),
      ),
    );
  } finally {
    spinner.remove();
  }
}
async function start() {
  try {
    if (['oauth-register', 'oauth-error'].includes(route().name)) return onboarding($('#app'));
    bootstrap = await api('/bootstrap');
    document.title = bootstrap.title || 'MCP Manager';
    try {
      me = await api('/me');
    } catch (e) {
      if (e.status !== 401) throw e;
    }
    if (me) {
      await openSession();
    } else auth(!bootstrap.initialized);
  } catch (e) {
    $('#app').replaceChildren(
      el(
        'div',
        { class: 'auth' },
        el(
          'section',
          { class: 'card stack' },
          el('h1', {}, '暂时无法连接'),
          el('div', { class: 'error' }, e.message),
          button('重试', start),
        ),
      ),
    );
  }
}
initializeTheme();
initializeNavigation();
enableTableDragging();
window.addEventListener('hashchange', () => {
  document.querySelectorAll('dialog').forEach((d) => d.close());
  run(render);
});
document.addEventListener('session-expired', () => {
  abort?.abort();
  me = null;
  document.querySelectorAll('dialog').forEach((d) => d.close());
  auth();
  toast('登录已过期，请重新登录。', 'warning');
});
start();
