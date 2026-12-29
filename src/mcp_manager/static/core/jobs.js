import { badge, button, el, empty, loading, toast } from './dom.js';
import { directDownload, previewJson } from './files.js';
import { detail, dialog } from './forms.js';
import { abortableDelay, api } from './http.js';

export const terminalJobStatus = (status) =>
  [
    'completed',
    'completed_with_errors',
    'interrupted',
    'complete',
    'failed',
    'cancelled',
    'done',
    'success',
  ].includes(status);
export function jobProgressModel(status = {}) {
  const total = Math.max(0, Number(status.total) || 0),
    completed = Math.min(total, Math.max(0, Number(status.completed) || 0));
  return {
    total,
    completed,
    succeeded: Math.max(0, Number(status.succeeded) || 0),
    failed: Math.max(0, Number(status.failed) || 0),
    cancelled: Math.max(0, Number(status.cancelled) || 0),
    percent: total ? Math.round((completed / total) * 100) : 0,
    status: status.status || 'queued',
    terminal: terminalJobStatus(status.status),
    error: status.error || '',
  };
}
export function renderJobProgress(status = {}) {
  const value = jobProgressModel(status),
    root = el('section', {
      class: 'job-progress',
      'aria-live': 'polite',
      'aria-busy': String(!value.terminal),
    });
  root.append(
    el(
      'div',
      { class: 'job-progress-head' },
      el('strong', {}, value.terminal ? '任务已结束' : '任务处理中'),
      badge(value.status),
    ),
    el('progress', { max: Math.max(1, value.total), value: value.completed, 'aria-label': '任务进度' }),
    el(
      'div',
      { class: 'job-counts' },
      el('span', {}, '已完成 ' + value.completed + ' / ' + value.total),
      el('span', {}, '成功 ' + value.succeeded),
      el('span', {}, '失败 ' + value.failed),
      el('span', {}, '取消 ' + value.cancelled),
    ),
  );
  if (value.error) root.append(el('div', { class: 'error', role: 'alert' }, value.error));
  return root;
}
export async function watchJob(job, signal, onProgress = () => {}) {
  if (!job?.id) return job;
  let current = job;
  while (!terminalJobStatus(current.status)) {
    await abortableDelay(1000, signal);
    current = await api('/jobs/' + job.id, { signal });
    onProgress(current);
  }
  return current;
}
export function jobResultBrowser(jobId, signal) {
  let cursor = null,
    next = null,
    history = [],
    epoch = 0;
  const body = el('div', { class: 'job-results', 'aria-live': 'polite' }),
    foot = el('div', { class: 'pagination' });
  const root = el('section', { class: 'stack' }, el('h3', {}, '逐项结果'), body, foot);
  async function load() {
    const request = ++epoch;
    body.replaceChildren(loading('正在加载结果摘要…'));
    foot.replaceChildren();
    try {
      const query = new URLSearchParams({ limit: '50' });
      if (cursor) query.set('cursor', cursor);
      const page = await api('/jobs/' + jobId + '/results?' + query, { signal });
      if (request !== epoch || signal?.aborted) return;
      body.replaceChildren(
        ...page.items.map((item) => {
          const ordinal = item.index,
            card = el(
              'article',
              { class: 'job-result-row' },
              el(
                'div',
                { class: 'job-result-summary' },
                el('strong', {}, '#' + (ordinal + 1)),
                badge(
                  item.cancelled
                    ? 'cancelled'
                    : item.outcome_unknown
                      ? 'outcome_unknown'
                      : item.ok
                        ? 'success'
                        : 'failed',
                ),
                el('span', { class: 'muted' }, item.error || item.item || ''),
              ),
            );
          card.append(
            button('有限预览', async () => {
              const value = await api('/jobs/' + jobId + '/results/' + ordinal, { signal });
              const preview = previewJson(value);
              dialog(
                '任务结果 #' + (ordinal + 1),
                el(
                  'div',
                  { class: 'stack' },
                  preview.truncated ? el('p', { class: 'notice' }, '预览已截断，请下载完整结果。') : null,
                  el('pre', {}, preview.text),
                  button('下载完整结果', () =>
                    directDownload('/jobs/' + jobId + '/results/' + ordinal + '/download', 'job-result.json'),
                  ),
                ),
              );
            }),
            button('下载', () =>
              directDownload('/jobs/' + jobId + '/results/' + ordinal + '/download', 'job-result.json'),
            ),
          );
          return card;
        }),
      );
      if (!page.items.length) body.append(empty('暂无逐项结果。'));
      next = page.next_cursor;
      const previous = button('上一页', () => {
          if (history.length) {
            cursor = history.pop();
            load();
          }
        }),
        forward = button('下一页', () => {
          if (next) {
            history.push(cursor);
            cursor = next;
            load();
          }
        });
      previous.disabled = !history.length;
      forward.disabled = !next;
      foot.append(el('span', { class: 'total' }, '共 ' + page.total + ' 项'), previous, forward);
    } catch (error) {
      if (error.name !== 'AbortError' && request === epoch)
        body.replaceChildren(el('div', { class: 'error', role: 'alert' }, error.message));
    }
  }
  load();
  return root;
}
export async function jobDialog(job, options = {}) {
  if (!job?.id) {
    detail('操作结果', job);
    return job;
  }
  const abort = new AbortController(),
    actions = el('div', { class: 'actions' });
  let status = renderJobProgress(job);
  const cancel = button(options.stopLabel || '取消后台任务', async () => {
    await api('/jobs/' + job.id + '/cancel', { method: 'POST' });
    toast('已请求取消任务', 'info');
  });
  actions.append(cancel);
  const hint = el('p', { class: 'muted' }, '关闭窗口仅停止状态观察，后台任务继续执行。');
  const content = el('div', { class: 'stack' }, hint, status, actions),
    d = dialog(options.title || '后台任务', content);
  d.addEventListener('close', () => abort.abort(), { once: true });
  const update = (current) => status.replaceWith((status = renderJobProgress(current)));
  try {
    const result = await watchJob(job, abort.signal, update);
    update(result);
    hint.textContent = '任务已结束，可按需查看分页结果。';
    const success = ['completed', 'complete', 'done', 'success'].includes(result.status);
    actions.replaceChildren(
      ...[
        el('span', { class: success ? 'muted' : 'error' }, success ? '已完成' : '任务结束，请查看详情'),
        result.completed
          ? button('查看逐项结果', () => {
              if (!content.querySelector('.job-results'))
                content.insertBefore(jobResultBrowser(job.id, abort.signal), actions);
            })
          : null,
        button(options.completeLabel || '关闭', () => d.close()),
      ].filter((node) => node != null),
    );
    if (success && options.autoCloseOnSuccess) d.close();
    return result;
  } catch (e) {
    if (e.name !== 'AbortError') {
      status.replaceWith(el('div', { class: 'error', role: 'alert' }, e.message));
      actions.replaceChildren(button('关闭', () => d.close()));
      toast(e.message, 'fail');
    }
    return null;
  }
}
export async function batchResults(path, ids, values) {
  const results = [];
  for (let offset = 0; offset < ids.length; offset += 500) {
    const batch = ids.slice(offset, offset + 500),
      value = await api(path, { method: 'POST', body: { ...values, ids: batch } });
    results.push(...(value.results || [{ ids: batch, ...value }]));
  }
  detail('批量操作结果', results);
  return results.every((item) => item.ok !== false);
}
export async function batchJobs(path, ids, values = {}, options = {}) {
  for (let offset = 0; offset < ids.length; offset += 500) {
    toast('提交批次 ' + (Math.floor(offset / 500) + 1) + ' / ' + Math.ceil(ids.length / 500));
    const result = await jobDialog(
      await api(path, { method: 'POST', body: { ...values, ids: ids.slice(offset, offset + 500) } }),
      options,
    );
    if (!result || !['completed', 'complete', 'done', 'success'].includes(result.status)) {
      toast('操作未全部完成，请查看任务详情', 'fail');
      return false;
    }
  }
  return true;
}
