import { tokens } from '../features/access/tokens.js';
import { users } from '../features/access/users.js';
import { dashboard } from '../features/dashboard.js';
import { leases } from '../features/leases.js';
import { auditLogs } from '../features/logs/audit-logs.js';
import { logs } from '../features/logs/calls.js';
import { profile } from '../features/profile/profile.js';
import { mcps } from '../features/services/list.js';
import { proposals } from '../features/services/proposals.js';

// The sidebar and route guard use the same page definitions.
export const pages = [
  { key: 'dashboard', label: '仪表盘', symbol: 'grid', section: '工作空间', mount: dashboard },
  { key: 'mcps', label: 'MCP 服务', symbol: 'server', section: '工作空间', adminOnly: true, mount: mcps },
  {
    key: 'proposals',
    label: 'MCP 审批',
    symbol: 'approval',
    section: '工作空间',
    adminOnly: true,
    mount: proposals,
  },
  { key: 'tokens', label: '访问令牌', symbol: 'key', section: '工作空间', mount: tokens },
  { key: 'leases', label: '连接管理', symbol: 'link', section: '运行监控', mount: leases },
  { key: 'logs', label: '调用日志', symbol: 'logs', section: '运行监控', mount: logs },
  {
    key: 'audit-logs',
    label: '审计日志',
    symbol: 'audit',
    section: '运行监控',
    adminOnly: true,
    mount: auditLogs,
  },
  { key: 'users', label: '用户管理', symbol: 'users', section: '账户与系统', adminOnly: true, mount: users },
  { key: 'profile', label: '个人资料', symbol: 'user', section: '账户与系统', mount: profile },
  {
    key: 'settings',
    label: '系统设置',
    symbol: 'settings',
    section: '账户与系统',
    adminOnly: true,
    async mount(main, signal, context) {
      const { settings } = await import('../features/settings/settings.js');
      if (!signal.aborted) settings(main, signal, context);
    },
  },
];
export function resolvePage(key, isAdmin) {
  const page = pages.find((item) => item.key === key) ?? pages[0];
  return page.adminOnly && !isAdmin ? null : page;
}
