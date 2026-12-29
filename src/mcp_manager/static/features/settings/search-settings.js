import { button, el, toast } from '../../core/dom.js';
import { check, field } from '../../core/forms.js';
import { api } from '../../core/http.js';

export async function embeddingSettings(signal) {
  const [saved, system] = await Promise.all([
    api('/settings/embedding', { signal }),
    api('/settings', { signal }),
  ]);
  const card = el(
    'section',
    { class: 'card stack' },
    el('h2', {}, '工具检索'),
    el(
      'p',
      { class: 'notice' },
      '按需发现优先匹配精确名称，并结合字段关键词、模糊匹配与向量语义检索。向量接口不可用时自动回退关键词检索。',
    ),
  );
  const enabled = check('启用向量语义检索', saved.enabled),
    grid = el('div', { class: 'form-grid settings-grid' });
  const definitions = [
    [
      'base_url',
      'Embedding 接口地址',
      'url',
      '例如 http://localhost:8098 或 http://localhost:8098/v1；也支持完整 /embeddings 地址。',
    ],
    [
      'model',
      'Embedding 模型',
      'text',
      '填写接口实际提供的 embedding 模型名，例如 BAAI/bge-m3。reranker 模型不能用于此接口。',
    ],
    [
      'api_key',
      'Embedding API Key',
      'password',
      '密钥加密保存。[REDACTED] 表示保留现有密钥，清空后保存则删除密钥。',
    ],
    [
      'timeout_seconds',
      '交互检索超时（秒）',
      'number',
      '默认 2 秒。填写 0–600 的整数，0 表示不设本地等待上限，以上游响应为准。接口报错或超时后回退关键词。',
    ],
    [
      'build_timeout_seconds',
      '后台向量构建超时（秒）',
      'number',
      '默认 30 秒。填写 0–600 的整数，0 表示不设本地等待上限，以上游响应为准。仅影响后台增量构建。',
    ],
    [
      'min_similarity',
      '最低语义相似度',
      'number',
      '范围 -1 到 1，默认 0.5；阈值越高，语义候选越少。已保存的自定义值不会自动更改。',
    ],
  ];
  const fields = {};
  for (const [key, label, type, hint] of definitions) {
    const f = field(label, saved[key], type, hint);
    f.input.setAttribute('aria-label', label);
    fields[key] = f.input;
    if (['timeout_seconds', 'build_timeout_seconds'].includes(key)) {
      f.input.min = 0;
      f.input.max = 600;
      f.input.step = 1;
    }
    if (key === 'min_similarity') {
      f.input.min = -1;
      f.input.max = 1;
      f.input.step = 0.01;
    }
    grid.append(f.node);
  }
  const status = el('p', { role: 'status', 'aria-live': 'polite' }),
    errors = el('p', { class: 'error', role: 'alert', hidden: true });
  const payload = () => ({
    enabled: enabled.input.checked,
    ...Object.fromEntries(
      definitions.map(([key, , type]) => [
        key,
        type === 'number' ? fields[key].valueAsNumber : fields[key].value,
      ]),
    ),
  });
  const busy = (value) => {
    save.disabled = value;
    probe.disabled = value;
  };
  const save = button(
    '保存检索设置',
    async () => {
      busy(true);
      errors.hidden = true;
      status.textContent = '正在保存…';
      try {
        const result = await api('/settings/embedding', { method: 'PATCH', body: payload() });
        for (const [key] of definitions) fields[key].value = result[key];
        status.textContent = '检索设置已保存。';
      } catch (e) {
        status.textContent = '';
        errors.textContent = e.message;
        errors.hidden = false;
      } finally {
        busy(false);
      }
    },
    'primary',
  );
  const probe = button('测试已保存的连接', async () => {
    busy(true);
    errors.hidden = true;
    status.textContent = '正在测试已保存的模型配置…';
    try {
      const result = await api('/settings/embedding/test', { method: 'POST' });
      status.textContent =
        result.status === 'ready'
          ? '连接正常：' + result.model + '，向量维度 ' + result.dimension + '。'
          : result.status === 'disabled'
            ? '向量检索未启用，请启用并保存后测试。'
            : '连接不可用，检索将回退关键词模式。原因：' + (result.reason || '未知');
    } catch (e) {
      status.textContent = '';
      errors.textContent = e.message;
      errors.hidden = false;
    } finally {
      busy(false);
    }
  });
  card.append(
    enabled.node,
    grid,
    el(
      'p',
      { class: 'notice' },
      '仅向该接口发送服务与工具的描述性元数据和检索语句，不发送 MCP 连接凭据或实际工具调用参数。',
    ),
    el('div', { class: 'actions' }, save, probe),
    status,
    errors,
  );
  const inject = check('启用内嵌资源注入', system['embedded_resource.inject'] === true);
  const native = check('对外暴露原生资源', system.exposeNativeResources !== false);
  const skills = check('向 Agent 发布上游技能', system.publishSkills !== false);
  const guide = check('发布 MMG 使用指南', system.publishMmgGuide !== false);
  const nativeHint = el(
    'p',
    { class: 'notice', hidden: native.input.checked },
    '需要按需发现资源时，可在访问令牌中开启「启用资源工具」。该选项独立控制 MMG 的资源搜索与读取工具。',
  );
  native.input.onchange = () => (nativeHint.hidden = native.input.checked);
  const compatibilityStatus = el('p', { role: 'status', 'aria-live': 'polite' }),
    compatibilityError = el('p', { class: 'error', role: 'alert', hidden: true });
  const compatibilitySave = button(
    '保存资源兼容设置',
    async () => {
      compatibilitySave.disabled = true;
      inject.input.disabled = true;
      native.input.disabled = true;
      skills.input.disabled = true;
      guide.input.disabled = true;
      compatibilityError.hidden = true;
      compatibilityStatus.textContent = '正在保存…';
      try {
        const result = await api('/settings', {
          method: 'PATCH',
          body: {
            'embedded_resource.inject': inject.input.checked,
            exposeNativeResources: native.input.checked,
            publishSkills: skills.input.checked,
            publishMmgGuide: guide.input.checked,
          },
        });
        inject.input.checked = result['embedded_resource.inject'];
        native.input.checked = result.exposeNativeResources;
        skills.input.checked = result.publishSkills;
        guide.input.checked = result.publishMmgGuide;
        nativeHint.hidden = native.input.checked;
        compatibilityStatus.textContent = '资源兼容设置已保存。';
        if (!native.input.checked)
          toast('已隐藏上游原生资源列表。需要按需发现资源时，可在令牌中开启「启用资源工具」。', 'warning');
      } catch (e) {
        compatibilityStatus.textContent = '';
        compatibilityError.textContent = e.message;
        compatibilityError.hidden = false;
      } finally {
        compatibilitySave.disabled = false;
        inject.input.disabled = false;
        native.input.disabled = false;
        skills.input.disabled = false;
        guide.input.disabled = false;
      }
    },
    'primary',
  );
  inject.input.setAttribute('aria-describedby', 'embedded-resource-hint');
  native.input.setAttribute('aria-describedby', 'native-resource-hint');
  guide.input.setAttribute('aria-describedby', 'publish-mmg-guide-hint');
  skills.input.setAttribute('aria-describedby', 'publish-skills-hint');
  const compatibility = el(
    'section',
    { class: 'card resource-compatibility' },
    el('h2', {}, '资源兼容'),
    el(
      'div',
      { class: 'resource-compat-option' },
      inject.node,
      el(
        'p',
        { id: 'embedded-resource-hint', class: 'muted' },
        '默认关闭。客户端不支持 embedded resource 时可开启，生成会话临时快照。关闭注入会清空快照。',
      ),
    ),
    el(
      'div',
      { class: 'resource-compat-option' },
      native.node,
      el(
        'p',
        { id: 'native-resource-hint', class: 'muted' },
        '默认开启。resources/list 会列出上游资源，包括标有「资源型」的技能文件。关闭后仅隐藏上游资源、模板、提示词及会话临时资源的原生列表。已授权的提示词仍可获取，已知 URI 仍可读取。',
      ),
    ),
    el(
      'div',
      { class: 'resource-compat-option' },
      el('div', { class: 'actions' }, skills.node, el('span', { class: 'badge blue' }, 'Beta')),
      el(
        'p',
        { id: 'publish-skills-hint', class: 'muted' },
        '默认开启。skills/list 和 skills/get 提供扩展型技能及成功生成清单的资源型技能。双标签表示上游同时提供两种入口，合并后优先使用扩展清单。关闭仅影响 Skills 扩展，不影响 resources/list 和令牌的资源工具。',
      ),
    ),
    el(
      'div',
      { class: 'resource-compat-option' },
      el('div', { class: 'actions' }, guide.node, el('span', { class: 'badge blue' }, 'Beta')),
      el(
        'p',
        { id: 'publish-mmg-guide-hint', class: 'muted' },
        '默认开启。内置指南独立加入 resources/list 和 skills/list，不受另外两个开关影响。关闭后从两个目录和资源工具中移除，指南 URI 也停止提供。',
      ),
    ),
    nativeHint,
    el('div', { class: 'actions' }, compatibilitySave),
    compatibilityStatus,
    compatibilityError,
  );
  return el('div', { class: 'stack' }, card, compatibility);
}
