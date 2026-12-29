import { allPages } from '../../core/http.js';

// Even administrators may only delegate their own permissions.
export const ownTokens = (signal) => allPages('/tokens', { view: 'mine' }, undefined, signal);
export const usable = (token) =>
  !token.disabled && (!token.expires_at || Date.parse(token.expires_at) > Date.now());
