import { button, el, pretty } from './dom.js';

export function field(label, value = '', type = 'text', hint = '') {
  const input = el(type === 'textarea' ? 'textarea' : 'input', type === 'textarea' ? {} : { type });
  input.value = value ?? '';
  return {
    input,
    node: el(
      'label',
      {},
      el('span', { class: 'field-label' }, label),
      input,
      hint ? el('small', {}, hint) : null,
    ),
  };
}
export function selectField(label, value, options) {
  const input = el(
    'select',
    { 'aria-label': label },
    ...options.map((o) => el('option', { value: Array.isArray(o) ? o[0] : o }, Array.isArray(o) ? o[1] : o)),
  );
  input.value = value;
  return { input, node: el('label', {}, el('span', { class: 'field-label' }, label), input) };
}
export function check(label, value = false) {
  const input = el('input', { type: 'checkbox', checked: value });
  return { input, node: el('label', { class: 'check' }, input, label) };
}
export function jsonField(label, value, hint = '') {
  const f = field(label, pretty(value), 'textarea', hint);
  f.input.className = 'json';
  f.value = () => {
    try {
      return JSON.parse(f.input.value);
    } catch (e) {
      f.input.focus();
      throw new Error(label + '：JSON 格式不正确，' + e.message);
    }
  };
  return f;
}
export function dialog(title, content) {
  const previous = document.activeElement;
  const d = el('dialog', { 'aria-label': title });
  d.append(
    el(
      'div',
      { class: 'dialog-head' },
      el('h2', {}, title),
      button('关闭', () => d.close()),
    ),
    el('div', { class: 'dialog-body' }, content),
  );
  document.body.append(d);
  d.addEventListener(
    'close',
    () => {
      d.remove();
      previous?.focus();
    },
    { once: true },
  );
  d.showModal();
  return d;
}
export function formDialog(title, fields, onSave, { saveLabel = '保存', before = [] } = {}) {
  const form = el('form', { class: 'stack' }, ...before, ...fields);
  const err = el('div', { class: 'error', hidden: true, role: 'alert' });
  const submit = el('button', { type: 'submit', class: 'primary' }, saveLabel);
  form.append(err, el('div', { class: 'actions dialog-foot' }, submit));
  const d = dialog(title, form);
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    submit.disabled = true;
    err.hidden = true;
    try {
      await onSave();
      d.close();
    } catch (x) {
      err.textContent = x.message;
      err.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
  return d;
}
export function detail(title, data) {
  dialog(title, el('pre', {}, pretty(data)));
}
export function formAction(title, fields, action, options = {}) {
  return new Promise((resolve) => {
    let success = false;
    const popup = formDialog(
      title,
      fields,
      async () => {
        success = (await action()) !== false;
      },
      options,
    );
    popup.addEventListener('close', () => resolve(success), { once: true });
  });
}
export const ask = (message, action) =>
  formAction('确认操作', [el('p', {}, message)], action, { saveLabel: '确认执行' });
