import { $, button, el, icon, siteBrand } from '../core/dom.js';
import { topActions } from './shell-controls.js';
import { notificationDot } from './update-ui.js';

let menuReturn = null,
  mobileNav = 'hidden';
const mobile = () => matchMedia('(max-width:720px)').matches;
function syncNavigation() {
  const small = mobile(),
    collapsed = small ? mobileNav === 'rail' : localStorage.getItem('mcp-sidebar') === 'collapsed',
    expanded = small && mobileNav === 'expanded';
  document.body.dataset.mobileNav = mobileNav;
  document.body.classList.toggle('sidebar-collapsed', collapsed);
  document.body.classList.toggle('menu-open', expanded);
  const side = $('.sidebar'),
    shell = $('.shell'),
    toggle = $('.collapse-toggle'),
    trigger = $('.mobile-menu');
  if (side) {
    side.inert = small && mobileNav === 'hidden';
    if (expanded) {
      side.setAttribute('role', 'dialog');
      side.setAttribute('aria-modal', 'true');
    } else {
      side.removeAttribute('role');
      side.removeAttribute('aria-modal');
    }
  }
  if (shell) shell.inert = expanded;
  if (toggle) {
    // The mobile drawer owns its toggle while the rest of the shell is inert.
    const controls = small ? $('.sidebar-controls') : $('.topbar > .actions');
    if (toggle.parentElement !== controls) controls.prepend(toggle);
    toggle.replaceChildren(
      icon(small ? (collapsed ? 'doubleRight' : 'doubleLeft') : 'menu'),
      el('span', { class: 'collapse-text' }, '收起'),
    );
    toggle.setAttribute('aria-label', collapsed ? '展开导航' : '折叠导航');
    toggle.setAttribute('aria-expanded', String(!collapsed));
  }
  trigger?.setAttribute('aria-expanded', String(small && mobileNav !== 'hidden'));
}
function setDrawer(state) {
  mobileNav = typeof state === 'boolean' ? (state ? 'expanded' : 'hidden') : state;
  if (mobileNav === 'expanded') menuReturn = document.activeElement;
  syncNavigation();
  if (mobileNav === 'expanded') $('.drawer-close')?.focus();
  else if (mobileNav === 'hidden') {
    $('.mobile-menu')?.focus();
    menuReturn = null;
  } else if (menuReturn?.isConnected) {
    menuReturn.focus();
    menuReturn = null;
  }
}
export function shell({
  me,
  siteTitle,
  isAdmin,
  translationConfig,
  refresh,
  onLogout,
  updateState,
  pages,
  current,
}) {
  const tooltip = el('div', { class: 'nav-tooltip', role: 'tooltip', id: 'nav-tooltip', hidden: true });
  let tooltipFor = null;
  const hide = () => {
    tooltip.hidden = true;
    tooltipFor = null;
  };
  const show = (link, label) => {
    if (!document.body.classList.contains('sidebar-collapsed')) return;
    tooltipFor = link;
    tooltip.textContent = label;
    const rect = link.getBoundingClientRect();
    tooltip.style.top = Math.min(rect.top, innerHeight - 48) + 'px';
    tooltip.style.left = rect.right + 12 + 'px';
    tooltip.hidden = false;
  };
  const bindTip = (link, label) => {
    let revealTouch = false,
      timer;
    link.addEventListener('pointerenter', (e) => {
      if (e.pointerType !== 'touch') show(link, typeof label === 'function' ? label() : label);
    });
    link.addEventListener('pointerleave', (e) => {
      clearTimeout(timer);
      if (e.pointerType !== 'touch') hide();
    });
    link.addEventListener('focus', () => show(link, typeof label === 'function' ? label() : label));
    link.addEventListener('blur', hide);
    link.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'touch' && document.body.classList.contains('sidebar-collapsed')) {
        revealTouch = tooltipFor !== link;
        show(link, typeof label === 'function' ? label() : label);
        timer = setTimeout(() => {
          revealTouch = true;
          show(link, typeof label === 'function' ? label() : label);
        }, 450);
      }
    });
    link.addEventListener('pointerup', () => clearTimeout(timer));
    link.addEventListener('pointercancel', () => {
      clearTimeout(timer);
      revealTouch = false;
    });
    link.addEventListener(
      'click',
      (e) => {
        if (revealTouch) {
          e.preventDefault();
          e.stopImmediatePropagation();
          revealTouch = false;
          return;
        }
        hide();
      },
      true,
    );
  };
  const collapse = button(
    '',
    () => {
      hide();
      if (mobile()) setDrawer(mobileNav === 'rail' ? 'expanded' : 'rail');
      else {
        localStorage.setItem(
          'mcp-sidebar',
          document.body.classList.contains('sidebar-collapsed') ? 'expanded' : 'collapsed',
        );
        syncNavigation();
      }
    },
    'collapse-toggle',
  );
  // Buttons act immediately on touch; long press titles are needed for navigation links.
  collapse.addEventListener('pointerenter', (e) => {
    if (e.pointerType !== 'touch') show(collapse, '展开');
  });
  collapse.addEventListener('pointerleave', hide);
  collapse.addEventListener('focus', () => show(collapse, '展开'));
  collapse.addEventListener('blur', hide);
  const sidebar = el(
    'aside',
    { class: 'sidebar', 'aria-label': '侧边导航' },
    siteBrand(siteTitle),
    el(
      'div',
      { class: 'sidebar-controls' },
      button('关闭导航', () => setDrawer('hidden'), 'drawer-close'),
      collapse,
    ),
  );
  const navigation = el('nav', { 'aria-label': '主导航', class: 'sidebar-nav' });
  let group;
  for (const { key, label, symbol, section } of pages) {
    if (group !== section) {
      group = section;
      navigation.append(el('div', { class: 'nav-label' }, section));
    }
    const count = key === 'settings' ? updateState?.notification_count || 0 : 0;
    const link = el(
      'a',
      {
        href: '#/' + key,
        class: 'nav-link ' + (current.key === key ? 'active' : ''),
        'aria-label': label,
        'aria-current': current.key === key ? 'page' : null,
        'aria-describedby': 'nav-tooltip',
      },
      icon(symbol),
      el('span', { class: 'nav-text' }, label),
      count ? notificationDot(count) : null,
    );
    bindTip(link, label);
    link.addEventListener('click', () => {
      hide();
      if (mobile() && mobileNav === 'expanded') setDrawer('rail');
    });
    navigation.append(link);
  }
  sidebar.append(navigation);
  const main = el('main', { id: 'main', tabindex: '-1' }),
    menu = button('', () => setDrawer(mobileNav === 'hidden' ? 'rail' : 'hidden'), 'mobile-menu');
  menu.append(icon('menu'));
  menu.setAttribute('aria-label', '打开导航');
  const backdrop = button('关闭导航', () => setDrawer('hidden'), 'drawer-backdrop');
  backdrop.tabIndex = -1;
  const actions = topActions({ me, isAdmin, translationConfig, onRefresh: refresh, onLogout });
  $('#app').replaceChildren(
    sidebar,
    backdrop,
    tooltip,
    el(
      'div',
      { class: 'shell' },
      el(
        'header',
        { class: 'topbar' },
        el(
          'div',
          { class: 'actions' },
          menu,
          el(
            'div',
            { class: 'breadcrumb' },
            el('span', {}, current.section),
            el('span', { 'aria-hidden': 'true' }, '/'),
            el('strong', {}, current.label),
          ),
        ),
        actions,
      ),
      main,
    ),
  );
  syncNavigation();
  return main;
}
export function initializeNavigation() {
  window.addEventListener('resize', syncNavigation);
  document.addEventListener('keydown', (e) => {
    if (document.body.classList.contains('menu-open')) {
      if (e.key === 'Escape') {
        e.preventDefault();
        setDrawer(false);
      }
      if (e.key === 'Tab') {
        const nodes = [...$('.sidebar').querySelectorAll('a,button')].filter(
          (n) => n.getClientRects().length,
        );
        const first = nodes[0],
          last = nodes.at(-1);
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    }
  });
}
