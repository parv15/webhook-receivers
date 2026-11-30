import 'server-only';

const DEFAULT_RECEIVER_URL = 'http://localhost:8000';

export const receiverUrl = (): string => (process.env.RECEIVER_URL?.trim() || DEFAULT_RECEIVER_URL).replace(/\/+$/, '');
export const adminToken = (): string => process.env.ADMIN_TOKEN ?? '';
export const dashboardPassword = (): string => process.env.DASHBOARD_PASSWORD ?? '';
