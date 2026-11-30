export type Payload = Record<string, unknown>;

export interface ReceiverEvent {
  seq: number;
  id: string;
  field: string;
  event: string | null;
  messageId: string | null;
  timestamp: string;
  receivedAt: string;
  signatureVersion: number;
  payload: Payload;
}

export interface EventsPage {
  events: ReceiverEvent[];
  nextBefore: number | null;
}

export interface Message {
  messageId: string;
  status: string;
  channel: string | null;
  templateName: string | null;
  reasonCode: string | null;
  reason: string | null;
  scheduledAt: string | null;
  lastEventAt: string;
  updatedAt: string;
}

export interface MessageDetail {
  message: Message;
  events: ReceiverEvent[];
}

export interface Reply {
  messageId: string;
  from: string;
  to: string | null;
  text: string | null;
  channel: string | null;
  complianceKeyword: boolean;
  receivedAt: string;
}

export interface OptOut {
  phone: string;
  optedOut: boolean;
  source: string | null;
  eventAt: string;
}

export interface Stats {
  events: number;
  messages: number;
  replies: number;
  optOuts: number;
  byField: Record<string, number>;
}

export interface Problem {
  code: string;
  message: string;
}

export interface Initial<T> {
  data: T | null;
  problem: Problem | null;
}

export interface ReceiverStatus {
  reachable: boolean;
  stack: string | null;
  address: string;
}

export const EVENT_FIELDS = ['message', 'templates', 'channel', 'contact', 'link', 'call'];
export const MESSAGE_ID_PATTERN = /^[A-Za-z0-9-]{1,64}$/;
export const LIST_LIMIT = 100;
