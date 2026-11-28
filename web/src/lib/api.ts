export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

export function registerUnauthorizedHandler(fn: UnauthorizedHandler) {
  onUnauthorized = fn;
}

async function parseErrorMessage(res: Response): Promise<string> {
  try {
    const text = await res.text();
    if (!text) return `HTTP ${res.status}`;
    try {
      const data = JSON.parse(text);
      if (typeof data.detail === 'string') return data.detail;
      if (Array.isArray(data.detail)) {
        return data.detail.map((d: { msg?: string }) => d.msg || JSON.stringify(d)).join('; ');
      }
      if (typeof data.message === 'string') return data.message;
      if (typeof data.error === 'string') return data.error;
      return text.slice(0, 240);
    } catch {
      return text.slice(0, 240);
    }
  } catch {
    return `HTTP ${res.status}`;
  }
}

export async function apiFetch<T = unknown>(url: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  const isForm = typeof FormData !== 'undefined' && init.body instanceof FormData;
  if (!isForm && init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(url, {
    ...init,
    headers,
    credentials: 'same-origin',
  });

  if (res.status === 401) {
    if (!url.includes('/api/auth/login') && !url.includes('/api/system/update/confirm-token')) {
      onUnauthorized?.();
    }
    const detail = await parseErrorMessage(res);
    throw new ApiError(401, detail || '登录已失效，请重新登录');
  }

  if (!res.ok) {
    const detail = await parseErrorMessage(res);
    throw new ApiError(res.status, detail);
  }

  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    return (await res.json()) as T;
  }
  return (await res.text()) as unknown as T;
}

export async function apiFetchWithTotal<T>(
  url: string,
  init: RequestInit = {},
): Promise<{ items: T; total: number }> {
  const headers = new Headers(init.headers || {});
  const res = await fetch(url, {
    ...init,
    headers,
    credentials: 'same-origin',
  });

  if (res.status === 401) {
    onUnauthorized?.();
    const detail = await parseErrorMessage(res);
    throw new ApiError(401, detail || '登录已失效');
  }

  if (!res.ok) {
    const detail = await parseErrorMessage(res);
    throw new ApiError(res.status, detail);
  }

  const totalRaw = res.headers.get('X-Total-Count');
  const items = (await res.json()) as T;
  const parsedTotal = totalRaw ? parseInt(totalRaw, 10) : NaN;
  const fallbackLen = Array.isArray(items) ? items.length : 0;
  return {
    items,
    total: Number.isFinite(parsedTotal) ? parsedTotal : fallbackLen,
  };
}
