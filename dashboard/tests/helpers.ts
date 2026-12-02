import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import type { AddressInfo } from 'node:net';

export interface SeenRequest {
  method: string;
  url: string;
  authorization: string | undefined;
}

export type Handler = (request: IncomingMessage, response: ServerResponse) => void;

export interface FakeReceiver {
  url: string;
  seen: SeenRequest[];
  handler: Handler;
  close: () => Promise<void>;
}

// Starts a local HTTP server on a free port. Tests swap `handler` to script each answer.
export async function startFakeReceiver(): Promise<FakeReceiver> {
  const seen: SeenRequest[] = [];
  const fake: FakeReceiver = {
    url: '',
    seen,
    handler: (_request, response) => {
      response.statusCode = 500;
      response.end();
    },
    close: () => Promise.resolve(),
  };
  const server: Server = createServer((request, response) => {
    seen.push({ method: request.method ?? '', url: request.url ?? '', authorization: request.headers.authorization });
    fake.handler(request, response);
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  fake.url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  fake.close = () =>
    new Promise<void>((resolve) => {
      server.closeAllConnections();
      server.close(() => resolve());
    });
  return fake;
}

export const sendJson = (response: ServerResponse, status: number, body: unknown, headers: Record<string, string> = {}) => {
  response.writeHead(status, { 'content-type': 'application/json', ...headers });
  response.end(JSON.stringify(body));
};

// Returns a URL on a port that nothing listens on.
export async function closedPortUrl(): Promise<string> {
  const server = createServer();
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  await new Promise<void>((resolve) => server.close(() => resolve()));
  return `http://127.0.0.1:${port}`;
}

let counter = 0;
// Each test uses its own client address so the module level failure counter never leaks between tests.
export const uniqueAddress = (): string => `203.0.113.${(++counter % 250) + 1}-${counter}`;

export const requestFrom = (address: string, url = 'http://dashboard.test/api/login', init: RequestInit = {}): Request => {
  const headers = new Headers(init.headers);
  headers.set('x-forwarded-for', address);
  return new Request(url, { ...init, headers });
};
