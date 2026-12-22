import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import { AppRoutes } from '../App';
import { ReviewerProvider } from '../hooks/ReviewerContext';

type InitialEntry = string | { pathname: string; search?: string; hash?: string; state?: unknown };

export interface MockResponseInit {
  status?: number;
  headers?: Record<string, string>;
}

export function jsonResponse(body: unknown, init: MockResponseInit = {}): Response {
  const status = init.status ?? 200;
  const headers: Record<string, string> = {
    'content-type': 'application/json',
    ...init.headers,
  };
  const normalized: Record<string, string> = {};
  for (const [key, value] of Object.entries(headers)) {
    normalized[key.toLowerCase()] = value;
  }
  const textBody = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status >= 200 && status < 300 ? 'OK' : `HTTP ${status}`,
    headers: { get: (name: string) => normalized[name.toLowerCase()] ?? null },
    json: async () => body,
    text: async () => textBody,
    blob: async () => new Blob([textBody], { type: normalized['content-type'] }),
  } as unknown as Response;
}

export function binaryResponse(body: string | Blob, init: MockResponseInit = {}): Response {
  const status = init.status ?? 200;
  const normalized: Record<string, string> = {};
  for (const [key, value] of Object.entries(init.headers ?? {})) {
    normalized[key.toLowerCase()] = value;
  }
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status >= 200 && status < 300 ? 'OK' : `HTTP ${status}`,
    headers: { get: (name: string) => normalized[name.toLowerCase()] ?? null },
    json: async () => JSON.parse(typeof body === 'string' ? body : '{}'),
    text: async () => (typeof body === 'string' ? body : ''),
    blob: async () => (body instanceof Blob ? body : new Blob([body])),
  } as unknown as Response;
}

export type FetchHandler = (url: URL, init: RequestInit) => Response | Promise<Response>;

export function mockFetch(handler: FetchHandler) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    const url = new URL(raw, 'http://localhost');
    return handler(url, init ?? {});
  });
  vi.stubGlobal('fetch', mock);
  return mock;
}

export function jsonBody<T = Record<string, unknown>>(init: RequestInit): T {
  return JSON.parse(String(init.body)) as T;
}

export function renderApp(initialEntry: InitialEntry = '/') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <ReviewerProvider>
        <AppRoutes />
      </ReviewerProvider>
    </MemoryRouter>,
  );
}
