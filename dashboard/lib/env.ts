import 'server-only';

const DEFAULT_RECEIVER_URL = 'http://localhost:8000';

export const receiverUrl = (): string => {
  const value = process.env.RECEIVER_URL?.trim() || DEFAULT_RECEIVER_URL;
  const withScheme = /^https?:\/\//i.test(value) ? value : `http://${value}`;
  return withScheme.replace(/\/+$/, '');
};
export const adminToken = (): string => process.env.ADMIN_TOKEN ?? '';
export const dashboardPassword = (): string => process.env.DASHBOARD_PASSWORD ?? '';
