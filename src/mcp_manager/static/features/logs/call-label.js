export const callKinds = {
  tool: '工具',
  resource: '普通资源',
  skill: '技能资源',
  prompt: '提示词',
  template: '资源模板',
  embedded: '临时资源',
};
export const callTarget = (row) =>
  row.target_name || row.tool_name || row.upstream_uri || row.resource_uri || '—';
export const callType = (row) => callKinds[row.call_kind || 'tool'] || row.call_kind;
export const callLabel = (row) =>
  (row.mcp_name || row.mcp_id || '—') + ' / ' + callType(row) + ' · ' + callTarget(row);
