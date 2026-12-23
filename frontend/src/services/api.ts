export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');

export class ApiError extends Error {
  status: number;
  detail: unknown;
  body: unknown;

  constructor(status: number, detail: unknown, body: unknown) {
    super(formatDetail(detail) || `Request failed with HTTP ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

function formatDetail(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const record = item as Record<string, unknown>;
          const loc = Array.isArray(record.loc) ? record.loc.join('.') : '';
          const msg = typeof record.msg === 'string' ? record.msg : JSON.stringify(record);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .join('; ');
  }
  if (detail && typeof detail === 'object') {
    const record = detail as Record<string, unknown>;
    if (typeof record.message === 'string') return record.message;
    return JSON.stringify(detail);
  }
  return '';
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message || `Request failed with HTTP ${error.status}`;
  }
  if (error instanceof Error && error.message) return error.message;
  return 'An unexpected error occurred.';
}

export function getErrorStatus(error: unknown): number | null {
  return error instanceof ApiError ? error.status : null;
}

/**
 * Returns the `validation_errors` list from a structured FastAPI 422 detail
 * such as `{ message, validation_errors }`, or an empty list.
 */
export function validationErrorsFrom(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const detail = error.detail;
  if (!detail || typeof detail !== 'object') return [];
  const errors = (detail as Record<string, unknown>).validation_errors;
  if (!Array.isArray(errors)) return [];
  return errors.filter((item): item is string => typeof item === 'string');
}

async function parseErrorBody(response: Response): Promise<unknown> {
  const contentType = response.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) {
    return response.json().catch(() => null);
  }
  return response.text().catch(() => '');
}

async function toApiError(response: Response): Promise<ApiError> {
  const body = await parseErrorBody(response);
  let detail: unknown = response.statusText || `HTTP ${response.status}`;
  if (body && typeof body === 'object' && 'detail' in body) {
    detail = (body as { detail: unknown }).detail;
  } else if (typeof body === 'string' && body.trim()) {
    detail = body;
  } else if (body && typeof body === 'object') {
    detail = body;
  }
  return new ApiError(response.status, detail, body);
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  json?: unknown;
  body?: BodyInit | null;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { json, headers: inputHeaders, ...init } = options;
  const headers = new Headers(inputHeaders);
  let body = options.body ?? null;
  if (json !== undefined) {
    headers.set('Content-Type', 'application/json');
    body = JSON.stringify(json);
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { ...init, headers, body });
  } catch {
    throw new ApiError(0, 'The API server could not be reached. Check that FastAPI is running.', null);
  }
  if (!response.ok) throw await toApiError(response);
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get('content-type') ?? '';
  if (contentType.includes('application/json')) return (await response.json()) as T;
  return (await response.text()) as unknown as T;
}

function queryString(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : '';
}

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1]);
    } catch {
      return utf8Match[1];
    }
  }
  const plainMatch = /filename="?([^";]+)"?/i.exec(header);
  return plainMatch?.[1] || fallback;
}

export {
  filenameFromDisposition,
  queryString,
  request,
  toApiError,
};
