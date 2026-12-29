import { button, el, icon, run, toast } from '../core/dom.js';
import { navigate } from '../core/navigation.js';
import { TRANSLATION_LANGUAGES, applyTranslation, preferredTranslationTarget } from './translation.js';

const themePreference = () => localStorage.getItem('mcp-theme') || 'system';

export function applyTheme(value = themePreference()) {
  const dark = value === 'dark' || (value === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
  document.body.classList.toggle('dark', dark);
  document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
}

export function setTheme(value) {
  localStorage.setItem('mcp-theme', value);
  applyTheme(value);
}

export function toggleTheme() {
  setTheme(document.body.classList.contains('dark') ? 'light' : 'dark');
}

export function initializeTheme() {
  applyTheme();
  matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
    if (themePreference() === 'system') applyTheme();
  });
}

function summary(name, label) {
  return el('summary', { class: 'icon-button', 'aria-label': label, title: label }, icon(name));
}

function themeMenu(onRefresh) {
  const box = el(
    'details',
    { class: 'action-menu' },
    summary(
      themePreference() === 'dark' ? 'moon' : themePreference() === 'light' ? 'sun' : 'monitor',
      '显示模式',
    ),
  );
  const menu = el('div', { class: 'action-menu-panel', role: 'menu' }, el('strong', {}, '显示模式'));
  for (const [value, label, name] of [
    ['light', '浅色', 'sun'],
    ['dark', '深色', 'moon'],
    ['system', '系统', 'monitor'],
  ]) {
    const item = button(
      label,
      () => {
        setTheme(value);
        box.open = false;
        onRefresh?.();
      },
      themePreference() === value ? 'active' : '',
    );
    item.prepend(icon(name));
    menu.append(item);
  }
  box.append(menu);
  return box;
}

function languageMenu(config) {
  const box = el('details', { class: 'action-menu' }, summary('globe', '切换语言'));
  const selected = preferredTranslationTarget(config);
  const input = el(
    'select',
    { 'aria-label': '目标语言' },
    ...TRANSLATION_LANGUAGES.map(([value, label]) => el('option', { value }, label)),
  );
  input.value = selected;
  input.onchange = () =>
    run(async () => {
      localStorage.setItem('mcp-translation-target', input.value);
      const result = await applyTranslation(config, input.value);
      result.warnings.forEach((message) => toast(message, 'warning'));
      box.open = false;
    });
  box.append(el('div', { class: 'action-menu-panel language-menu' }, el('strong', {}, '翻译为'), input));
  return box;
}

function accountMenu(me, isAdmin, onLogout) {
  const name = me.username || '';
  const trigger = summary('user', '账户菜单');
  trigger.replaceChildren(
    el(
      'span',
      { class: 'account-avatar', 'aria-hidden': 'true' },
      Array.from(name)[0]?.toUpperCase() || icon('user'),
    ),
    el('span', { class: 'account-name' }, name),
  );
  const box = el('details', { class: 'action-menu account-menu' }, trigger);
  const action = (label, fn, kind = '') =>
    button(
      label,
      async () => {
        box.open = false;
        await fn();
      },
      kind,
    );
  const info = el(
    'div',
    { class: 'account-summary' },
    el('strong', {}, me.username),
    el('span', { class: 'muted' }, isAdmin ? '管理员' : '用户'),
    me.email ? el('span', { class: 'muted' }, me.email) : null,
  );
  box.append(
    el(
      'div',
      { class: 'action-menu-panel' },
      info,
      action('个人资料', () => navigate('profile')),
      ...(isAdmin ? [action('系统设置', () => navigate('settings'))] : []),
      action('退出登录', onLogout, 'danger'),
    ),
  );
  return box;
}

let menuEventsInstalled = false;
function coordinateMenus(actions) {
  if (!menuEventsInstalled) {
    document.addEventListener(
      'click',
      (event) => {
        for (const menu of document.querySelectorAll('.top-actions details.action-menu[open]')) {
          if (!menu.contains(event.target)) menu.open = false;
        }
      },
      true,
    );
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const menus = [...document.querySelectorAll('.top-actions details.action-menu[open]')];
      if (menus.length) {
        menus.forEach((menu) => {
          menu.open = false;
        });
        menus.at(-1).querySelector('summary')?.focus();
        event.preventDefault();
      }
    });
    menuEventsInstalled = true;
  }
  for (const menu of actions.querySelectorAll('details.action-menu'))
    menu.setAttribute('name', 'mmg-top-actions');
  actions.addEventListener(
    'toggle',
    (event) => {
      if (!event.target.open) return;
      for (const other of actions.querySelectorAll('details.action-menu'))
        if (other !== event.target) other.open = false;
    },
    true,
  );
  return actions;
}
export function topActions({ me, isAdmin, translationConfig, onLogout, onRefresh }) {
  return coordinateMenus(
    el(
      'div',
      { class: 'top-actions' },
      translationConfig.enabled ? languageMenu(translationConfig) : null,
      themeMenu(onRefresh),
      accountMenu(me, isAdmin, onLogout),
    ),
  );
}
