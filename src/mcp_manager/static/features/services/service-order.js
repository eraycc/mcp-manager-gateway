import { el, toast } from '../../core/dom.js';
import { api } from '../../core/http.js';

export function createServiceOrder(path, signal) {
  const selector = '[data-service-position]';
  let root,
    reload,
    drag,
    saving = false;

  async function move(input, position) {
    const previous = Number(input.defaultValue);
    input.value = previous;
    if (saving || position === previous || signal?.aborted) return;
    const max = Number(input.max);
    if (!Number.isInteger(position) || position < 1 || position > max) {
      toast('请输入 1 到 ' + max + ' 之间的整数序号', 'warning');
      return;
    }
    saving = true;
    root.setAttribute('aria-busy', 'true');
    try {
      await api(path, { method: 'PATCH', body: { service_id: input.dataset.servicePosition, position } });
      if (!signal?.aborted) {
        await reload();
        toast('顺序已保存 · 第 ' + position + ' 位', 'success');
      }
    } catch (error) {
      if (signal?.aborted || error.handled) return;
      if ([404, 422].includes(error.status)) await reload();
      toast('保存排序失败：' + error.message, 'warning');
    } finally {
      saving = false;
      root.removeAttribute('aria-busy');
    }
  }

  function clearDrag() {
    if (!drag) return;
    const { handle, pointerId, row, target, frame } = drag;
    drag = null;
    cancelAnimationFrame(frame);
    row.classList.remove('service-sort-source');
    target?.removeAttribute('data-service-drop');
    root.classList.remove('service-sorting');
    if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
  }

  const rowFor = (node) => node.closest('[data-row-id]');
  function updateTarget() {
    const { y, rows, row, target: previous } = drag;
    const target = rows.find((candidate) => candidate.getBoundingClientRect().bottom > y) || rows.at(-1);
    if (target === previous) return;
    previous?.removeAttribute('data-service-drop');
    drag.target = target;
    if (target !== row) {
      target.dataset.serviceDrop = rows.indexOf(row) < rows.indexOf(target) ? 'after' : 'before';
    }
  }

  function autoScroll() {
    if (!drag) return;
    if (!root.isConnected || !drag.row.isConnected) {
      clearDrag();
      return;
    }
    const top = Math.max(0, document.querySelector('.topbar')?.getBoundingClientRect().bottom || 0);
    const edge = 60;
    const speed =
      drag.y < top + edge
        ? -Math.min(20, (top + edge - drag.y) / 3)
        : drag.y > innerHeight - edge
          ? Math.min(20, (drag.y - innerHeight + edge) / 3)
          : 0;
    if (speed) {
      window.scrollBy({ top: speed, behavior: 'instant' });
      updateTarget();
    }
    drag.frame = requestAnimationFrame(autoScroll);
  }

  function bind(container, refresh) {
    root = container;
    reload = refresh;
    root.addEventListener(
      'pointerdown',
      (event) => {
        const handle = event.target.closest('[data-service-sort-handle]');
        if (!handle || !event.isPrimary || event.button !== 0 || saving || drag) return;
        const row = rowFor(handle);
        const rows = [...root.querySelectorAll(selector)].map(rowFor);
        if (rows.length < 2) return;
        event.preventDefault();
        handle.setPointerCapture(event.pointerId);
        drag = { handle, pointerId: event.pointerId, y: event.clientY, start: event.clientY, row, rows };
      },
      { signal },
    );
    root.addEventListener(
      'pointermove',
      (event) => {
        if (drag?.pointerId !== event.pointerId) return;
        drag.y = event.clientY;
        if (!drag.frame) {
          if (Math.abs(drag.y - drag.start) < 5) return;
          drag.row.classList.add('service-sort-source');
          root.classList.add('service-sorting');
          drag.frame = requestAnimationFrame(autoScroll);
        }
        updateTarget();
      },
      { signal },
    );
    root.addEventListener(
      'pointerup',
      (event) => {
        if (drag?.pointerId !== event.pointerId) return;
        const { row, target } = drag;
        clearDrag();
        if (target && target !== row) {
          move(row.querySelector(selector), Number(target.querySelector(selector).defaultValue));
        }
      },
      { signal },
    );
    const cancel = (event) => {
      if (drag?.pointerId === event.pointerId) clearDrag();
    };
    root.addEventListener('pointercancel', cancel, { signal });
    root.addEventListener('lostpointercapture', cancel, { signal });
    signal?.addEventListener('abort', clearDrag, { once: true });
  }

  function controls(row, total) {
    if (!Number.isInteger(row.sort_index)) return null;
    const input = el('input', {
      type: 'number',
      min: 1,
      max: total,
      step: 1,
      value: row.sort_index,
      inputmode: 'numeric',
      'aria-label': row.name + ' 的全局序号',
      title: '输入目标序号，可跨页移动',
      'data-service-position': row.id,
      style: '--position-digits:' + String(total ?? row.sort_index).length,
    });
    input.addEventListener('change', () => move(input, input.valueAsNumber));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        input.blur();
      } else if (event.key === 'Escape') {
        input.value = input.defaultValue;
        input.blur();
      }
    });
    return el(
      'div',
      { class: 'service-sort' },
      el('span', { 'data-service-sort-handle': '', 'aria-hidden': 'true', title: '拖动排序 ' + row.name }),
      input,
    );
  }

  return {
    bind,
    controls,
    get busy() {
      return Boolean(
        drag ||
          saving ||
          (root?.contains(document.activeElement) && document.activeElement.matches(selector)),
      );
    },
  };
}
