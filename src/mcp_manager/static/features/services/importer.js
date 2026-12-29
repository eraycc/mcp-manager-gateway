import { badge, button, el, empty, pretty, toast } from '../../core/dom.js';
import { detail, dialog, field, formDialog, jsonField, selectField } from '../../core/forms.js';
import { api } from '../../core/http.js';
import { jobDialog } from '../../core/jobs.js';

const channels = [
  ['generic', '通用 MCP JSON'],
  ['codex', 'Codex'],
  ['claude', 'Claude'],
  ['dsh', 'DSH'],
];
export function importPage(entries, q = '', page = 1, pageSize = 50) {
  const query = q.trim().toLocaleLowerCase(),
    matching = query
      ? entries.filter((entry) =>
          [entry.item?.name, entry.item?.slug, entry.item?.description, entry.status]
            .join(' ')
            .toLocaleLowerCase()
            .includes(query),
        )
      : entries;
  const pages = Math.max(1, Math.ceil(matching.length / pageSize)),
    current = Math.min(pages, Math.max(1, page));
  return {
    items: matching.slice((current - 1) * pageSize, current * pageSize),
    total: matching.length,
    page: current,
    pages,
  };
}
const examples = {
  generic: pretty({ mcpServers: { example: { command: 'uv', args: ['run', 'server.py'] } } }),
  codex: '[mcp_servers.example]\ncommand = "uv"\nargs = ["run", "server.py"]',
  claude: pretty({ mcpServers: { example: { command: 'node', args: ['server.js'] } } }),
  dsh: pretty({
    version: 1,
    entries: [{ name: 'example', type: 'http', url: 'https://example.com/mcp', disabled: false }],
  }),
};
export async function mcpImport(refresh) {
  let entries = [],
    serial = 0,
    active = 0,
    done = 0,
    total = 0,
    jsonDirty = false,
    editorSynced = false,
    closed = false,
    revision = 0,
    scanEpoch = 0,
    page = 1,
    drawTimer;
  const abort = new AbortController(),
    channel = selectField('配置来源', 'generic', channels),
    raw = field(
      '原始配置',
      examples.generic,
      'textarea',
      '支持粘贴原始配置、上传文件或扫描服务器上的客户端配置。',
    );
  raw.input.className = 'json';
  const file = el('input', {
      type: 'file',
      accept: '.json,.toml,.txt,.yml,.yaml',
      'aria-label': '上传配置文件',
    }),
    sourceBox = el('div', { class: 'stack' }),
    errors = el('div', { class: 'error', hidden: true, role: 'alert' }),
    rows = el('div', { class: 'stack' }),
    summary = el('p', { class: 'muted', role: 'status' }),
    progress = el('p', { class: 'notice', hidden: true, role: 'status' }),
    entrySearch = field('搜索待导入服务', '', 'search'),
    entryPager = el('div', { class: 'pagination' });
  const unified = jsonField(
      '待导入服务 JSON',
      [],
      '此处是待导入列表的完整配置。修改后点击“应用 JSON 修改”；先前诊断立即失效。',
    ),
    conflict = selectField('名称冲突处理', 'skip', [
      ['skip', '跳过已有服务'],
      ['replace', '替换已有服务'],
      ['copy', '创建副本'],
    ]);
  function isCurrent(snapshot) {
    if (closed) return false;
    if (snapshot !== revision || jsonDirty) {
      toast('配置已变化，已忽略旧操作结果');
      return false;
    }
    return true;
  }
  function showImportResult(title, result) {
    const job = result.refresh_job;
    dialog(
      title,
      el(
        'div',
        { class: 'stack' },
        job
          ? el(
              'p',
              { class: 'notice' },
              '已提交工具缓存后台刷新。请查看任务结果确认工具目录就绪；失败项会逐条显示。',
            )
          : null,
        el('pre', {}, pretty(result)),
        job ? button('查看缓存刷新任务', () => jobDialog(job)) : null,
      ),
    );
  }
  function showError(e) {
    errors.textContent = e instanceof Error ? e.message : pretty(e);
    errors.hidden = false;
  }
  function ensure() {
    if (jsonDirty) throw new Error('请先应用待导入服务 JSON 修改');
    if (!entries.length) throw new Error('请先解析配置');
  }
  function invalidate(entry) {
    entry.revision++;
    entry.snapshot = null;
    entry.status = '未诊断';
    entry.error = '';
  }
  function sync() {
    jsonDirty = false;
    editorSynced = false;
  }
  function syncEditor() {
    unified.input.value = pretty(entries.map((x) => x.item));
    jsonDirty = false;
    editorSynced = true;
  }
  function make(item) {
    return {
      id: ++serial,
      item: structuredClone(item),
      revision: 0,
      status: '未诊断',
      snapshot: null,
      error: '',
    };
  }
  function add(items) {
    revision++;
    entries.push(...items.map(make));
    sync();
    draw();
  }
  function validate(items) {
    if (!Array.isArray(items)) throw new Error('待导入配置必须为数组');
    for (const x of items)
      if (
        !x ||
        typeof x !== 'object' ||
        !x.name ||
        !['stdio', 'streamable-http', 'sse', 'rest'].includes(x.transport) ||
        !x.config ||
        typeof x.config !== 'object'
      )
        throw new Error('每个服务需要 name、合法 transport 与 config 对象');
    return items;
  }
  unified.input.addEventListener('input', () => {
    revision++;
    jsonDirty = true;
    draw();
  });
  entrySearch.input.addEventListener('input', () => {
    clearTimeout(drawTimer);
    drawTimer = setTimeout(() => {
      page = 1;
      draw();
    }, 200);
  });
  function draw() {
    const view = importPage(entries, entrySearch.input.value, page);
    page = view.page;
    summary.textContent =
      '待导入 ' +
      entries.length +
      ' 个服务 · 当前匹配 ' +
      view.total +
      ' 个 · 已验证 ' +
      entries.filter((x) => x.status === '诊断成功').length +
      ' 个';
    rows.replaceChildren();
    if (!view.items.length) {
      rows.append(empty(entries.length ? '暂无匹配服务。' : '解析原始配置后，在这里核对和编辑服务。'));
    }
    for (const entry of view.items) {
      const item = entry.item,
        diagnose = button(entry.status === '诊断中' ? '诊断中…' : '诊断 / 发现工具', () =>
          diagnoseOne(entry),
        );
      diagnose.disabled = entry.status === '诊断中' || active >= 3 || jsonDirty;
      rows.append(
        el(
          'article',
          { class: 'card import-entry', 'data-entry-id': entry.id },
          el(
            'div',
            { class: 'actions' },
            el('strong', {}, item.name),
            badge(item.transport),
            badge(entry.status),
            button('编辑配置', () => edit(entry)),
            button(
              '移除',
              () => {
                ensure();
                if (entry.status === '诊断中') throw new Error('请等待此服务诊断结束后再移除');
                revision++;
                entries = entries.filter((x) => x !== entry);
                invalidate(entry);
                sync();
                draw();
              },
              'danger',
            ),
          ),
          el('p', { class: 'muted' }, item.description || item.slug || ''),
          entry.error ? el('p', { class: 'error' }, entry.error) : null,
          el(
            'div',
            { class: 'actions' },
            diagnose,
            entry.snapshot
              ? button('查看能力摘要', () =>
                  detail(item.name + ' · 诊断摘要', {
                    tool_count: entry.snapshot.tool_count ?? entry.snapshot.tools?.length ?? 0,
                    resource_count: entry.snapshot.resource_count ?? entry.snapshot.resources?.length ?? 0,
                    prompt_count: entry.snapshot.prompt_count ?? entry.snapshot.prompts?.length ?? 0,
                    skill_count: entry.snapshot.skill_count ?? entry.snapshot.skills?.length ?? 0,
                    template_count: entry.snapshot.template_count ?? entry.snapshot.templates?.length ?? 0,
                    cache_error: entry.snapshot.cache_error || null,
                  }),
                )
              : null,
          ),
        ),
      );
    }
    entryPager.replaceChildren();
    const previous = button('上一页', () => {
        page--;
        draw();
      }),
      next = button('下一页', () => {
        page++;
        draw();
      });
    previous.disabled = page <= 1;
    next.disabled = page >= view.pages;
    entryPager.append(
      el('span', { class: 'total' }, '第 ' + page + ' / ' + view.pages + ' 页'),
      previous,
      next,
    );
  }
  function edit(entry) {
    ensure();
    const json = jsonField(
      '服务配置 JSON',
      entry.item,
      '可编辑名称、传输协议、鉴权和所有扩展配置。保存后需重新诊断。',
    );
    formDialog('编辑待导入服务', [json.node], async () => {
      revision++;
      entry.item = validate([json.value()])[0];
      invalidate(entry);
      sync();
      draw();
    });
  }
  async function parse(data = raw.input.value, sourceChannel = channel.input.value) {
    if (jsonDirty) throw new Error('请先应用待导入服务 JSON 修改');
    if (sourceChannel !== channel.input.value) throw new Error('配置来源已切换，请重新扫描或载入');
    const snapshot = revision;
    errors.hidden = true;
    const result = await api('/mcps/import-preview', {
      method: 'POST',
      body: { data, channel: sourceChannel },
      signal: abort.signal,
    });
    if (!isCurrent(snapshot)) return;
    if (result.errors?.length) showError(result.errors);
    add(result.items || []);
    return result;
  }
  async function diagnoseOne(entry, batch = false) {
    ensure();
    if (active >= 3 || entry.status === '诊断中') return;
    const revision = entry.revision;
    entry.status = '诊断中';
    entry.error = '';
    active++;
    draw();
    try {
      const snapshot = await api('/mcps/diagnose', {
        method: 'POST',
        body: { transport: entry.item.transport, config: entry.item.config, summary: true },
        signal: abort.signal,
      });
      if (entry.revision === revision) {
        entry.snapshot = snapshot;
        entry.status = snapshot.cache_error ? '诊断失败' : '诊断成功';
        entry.error = snapshot.cache_error || '';
      }
    } catch (e) {
      if (entry.revision === revision) {
        entry.status = e.name === 'AbortError' ? '已取消' : '诊断失败';
        entry.error = e.name === 'AbortError' ? '' : e.message;
      }
    } finally {
      active--;
      if (batch) done++;
      if (!closed) {
        progress.textContent =
          '诊断进度 ' + done + ' / ' + total + ' · 正在执行 ' + active + ' 个（最多 3 个并发）';
        draw();
      }
    }
  }
  async function diagnoseAll() {
    ensure();
    if (active) throw new Error('请等待当前诊断完成');
    const queue = [...entries];
    total = queue.length;
    done = 0;
    progress.hidden = false;
    const worker = async () => {
      while (queue.length && !closed) {
        const next = queue.shift();
        if (!entries.includes(next)) {
          done++;
          continue;
        }
        await diagnoseOne(next, true);
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    if (!closed) toast('全部诊断已结束，请检查逐项结果');
  }
  channel.input.addEventListener('change', () => {
    revision++;
    scanEpoch++;
    sourceBox.replaceChildren();
    errors.hidden = true;
  });
  raw.input.addEventListener('input', () => revision++);
  const scan = button('扫描配置位置', async () => {
    const requestChannel = channel.input.value,
      epoch = ++scanEpoch;
    errors.hidden = true;
    sourceBox.replaceChildren(el('p', { role: 'status' }, '正在扫描…'));
    try {
      const result = await api('/mcps/import-sources?channel=' + encodeURIComponent(requestChannel), {
        signal: abort.signal,
      });
      if (closed || epoch !== scanEpoch || requestChannel !== channel.input.value) return;
      sourceBox.replaceChildren();
      if (result.sources?.length === 1) {
        revision++;
        raw.input.value = result.sources[0].content;
      }
      if (result.errors?.length) showError(result.errors);
      if (!result.sources?.length) sourceBox.append(empty('未找到可读取的配置文件，可直接粘贴或上传。'));
      for (const source of result.sources || [])
        sourceBox.append(
          el(
            'div',
            { class: 'card stack' },
            el('strong', { class: 'code' }, source.path),
            button('载入原始配置', () => {
              if (channel.input.value !== requestChannel) return;
              revision++;
              raw.input.value = source.content;
              toast('已载入，请点击解析配置');
            }),
            button('解析此文件并追加', () => parse(source.content, requestChannel)),
          ),
        );
    } catch (e) {
      if (epoch === scanEpoch && !closed) {
        sourceBox.replaceChildren();
        throw e;
      }
    }
  });
  file.onchange = async () => {
    const snapshot = revision,
      requestChannel = channel.input.value;
    try {
      if (file.files[0]) {
        const content = await file.files[0].text();
        if (closed || snapshot !== revision || requestChannel !== channel.input.value) return;
        revision++;
        raw.input.value = content;
        toast('文件已载入，请点击解析配置');
      }
    } catch (e) {
      showError(e);
    }
  };
  const parseButton = button(
    '解析配置',
    async () => {
      parseButton.disabled = true;
      try {
        await parse();
      } finally {
        parseButton.disabled = false;
      }
    },
    'primary',
  );
  const sourcePanel = el(
    'section',
    { class: 'stack' },
    el('h3', {}, '1. 获取原始配置'),
    channel.node,
    el(
      'div',
      { class: 'actions' },
      file,
      scan,
      button('载入来源示例', () => {
        revision++;
        raw.input.value = examples[channel.input.value];
      }),
    ),
    raw.node,
    parseButton,
    sourceBox,
  );
  const apply = button('应用 JSON 修改', () => {
    const items = validate(unified.value());
    revision++;
    entries = items.map(make);
    sync();
    draw();
    toast('配置已更新，诊断结果已失效');
  });
  const editor = el('details', {}, el('summary', {}, '统一 JSON 编辑'), unified.node, apply);
  editor.addEventListener('toggle', () => {
    if (editor.open && !editorSynced) syncEditor();
  });
  const listPanel = el(
    'section',
    { class: 'stack' },
    el('h3', {}, '2. 核对、编辑与诊断'),
    summary,
    entrySearch.node,
    el(
      'div',
      { class: 'actions' },
      button('诊断全部服务', diagnoseAll),
      button('去重', async () => {
        ensure();
        const snapshot = revision;
        const result = await api('/mcps/import-deduplicate', {
          method: 'POST',
          body: { data: entries.map((x) => x.item) },
          signal: abort.signal,
        });
        if (!isCurrent(snapshot)) return;
        revision++;
        entries = (result.items || []).map(make);
        sync();
        draw();
        detail('去重结果', { duplicates: result.duplicates || [], errors: result.errors || [] });
      }),
    ),
    progress,
    rows,
    entryPager,
    editor,
  );
  const importButton = button(
    '确认导入',
    async () => {
      ensure();
      const snapshot = revision,
        submitted = [...entries],
        payload = structuredClone(entries.map((x) => x.item)),
        policy = conflict.input.value;
      formDialog(
        '确认导入服务',
        [
          el(
            'p',
            {},
            '将导入 ' +
              entries.length +
              ' 个服务，其中 ' +
              entries.filter((x) => x.status !== '诊断成功').length +
              ' 个未通过诊断。冲突策略：' +
              conflict.input.selectedOptions[0].textContent,
          ),
        ],
        async () => {
          ensure();
          if (snapshot !== revision) throw new Error('配置已变化，请关闭确认窗口后重新核对');
          const result = await api('/mcps/import', {
            method: 'POST',
            body: { data: payload, conflict: policy },
            signal: abort.signal,
          });
          if (closed) return;
          if (result.errors?.length) {
            if (isCurrent(snapshot)) {
              const successful = new Set(
                (result.results || [])
                  .filter((x) => ['imported', 'skipped'].includes(x.status))
                  .map((x) => x.name),
              );
              const failed = new Set(result.errors.map((x) => x.name));
              const globalError = result.errors.some((x) => !x.name);
              entries = submitted.filter(
                (x) => globalError || failed.has(x.item.name) || !successful.has(x.item.name),
              );
              for (const entry of entries) {
                entry.status = '导入失败';
                entry.error =
                  result.errors
                    .filter((x) => !x.name || x.name === entry.item.name)
                    .map((x) => x.error)
                    .join('; ') || '未完成导入，请核对配置后重试';
              }
              revision++;
              sync();
              draw();
              showError(result.errors);
            }
            showImportResult('部分导入结果', result);
            refresh();
            return;
          }
          d.close();
          showImportResult('导入结果', result);
          refresh();
        },
        { saveLabel: '执行导入' },
      );
    },
    'primary',
  );
  const finalPanel = el(
    'section',
    { class: 'stack' },
    el('h3', {}, '3. 导入服务'),
    conflict.node,
    importButton,
  );
  const steps = el(
    'nav',
    { class: 'tabs import-steps', 'aria-label': '导入步骤' },
    button('1 获取配置', () => sourcePanel.scrollIntoView({ block: 'start' })),
    button('2 编辑与诊断', () => listPanel.scrollIntoView({ block: 'start' })),
    button('3 确认导入', () => finalPanel.scrollIntoView({ block: 'start' })),
  );
  const body = el(
    'div',
    { class: 'stack' },
    steps,
    el(
      'p',
      { class: 'notice' },
      '先解析并核对配置，再按需诊断工具。诊断会真实连接服务，但不会保存配置；最终确认后才写入服务列表。',
    ),
    sourcePanel,
    errors,
    listPanel,
    finalPanel,
  );
  const d = dialog('导入 MCP 配置', body);
  d.classList.add('import-dialog');
  d.addEventListener('close', () => {
    closed = true;
    abort.abort();
  });
  sync();
  draw();
}
