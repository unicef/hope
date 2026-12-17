import {
  isUnauthenticatedResponse,
  pendingForever,
  redirectToLogin,
} from '@utils/auth';

// Expired session: redirect to login. The caller then never settles instead of rendering an error.
const isSessionExpired = async (response: Response): Promise<boolean> => {
  if (response.status !== 401 && response.status !== 403) return false;
  let content: unknown;
  try {
    content = await response.clone().json();
  } catch {
    content = undefined;
  }
  if (!isUnauthenticatedResponse(response.status, content)) return false;
  redirectToLogin();
  return true;
};

export const api = {
  baseURL: '/api/rest/',
  headers: {
    Accept: 'application/json',
  },
  cache: new Map(),

  buildParams(data: Record<string, any> = {}) {
    const params = new URLSearchParams();

    Object.entries(data).forEach(([key, value]) => {
      if (typeof key !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(key)) {
        throw new Error('Invalid parameter key');
      }

      if (Array.isArray(value)) {
        value.forEach((v) => {
          if (typeof v !== 'string' && typeof v !== 'number') {
            throw new Error('Invalid parameter value');
          }
          params.append(key, encodeURIComponent(v.toString()));
        });
      } else {
        if (typeof value !== 'string' && typeof value !== 'number') {
          throw new Error('Invalid parameter value');
        }
        params.append(key, encodeURIComponent(value.toString()));
      }
    });

    return params.toString();
  },

  async get(url: string, params: Record<string, any> = {}, filename?: string) {
    const query = this.buildParams(params);
    const cacheKey = url + (query ? `?${query}` : '');

    const cached = this.cache.get(cacheKey);
    const headers = { ...this.headers };

    if (cached && cached.etag) {
      headers['If-None-Match'] = cached.etag;
    }

    const response = await fetch(`${this.baseURL}${cacheKey}`, {
      headers,
    });

    if (await isSessionExpired(response)) return pendingForever<never>();

    if (response.status === 304) {
      return cached.data;
    }

    if (!response.ok) {
      throw new Error(`Error fetching data from ${url}`);
    }

    // Handle download if URL includes "download"
    if (url.includes('download')) {
      const blob = await response.blob();
      const downloadUrl = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = downloadUrl;
      a.download = filename || url.split('/').pop() || 'download';
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(downloadUrl);
      return;
    }

    const etag = response.headers.get('ETag');
    const data = await response.json();

    if (etag && data !== undefined && data !== null) {
      this.cache.set(cacheKey, { etag, data });
    }
    return data;
  },

  async post(url: string, data: Record<string, any> | FormData) {
    const isFormData = data instanceof FormData;
    const fetchOptions: RequestInit = {
      method: 'POST',
      headers: {
        ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
      },
      body: isFormData ? data : JSON.stringify(data),
    };

    const response = await fetch(`${this.baseURL}${url}`, fetchOptions);

    if (await isSessionExpired(response)) return pendingForever<never>();

    if (!response.ok) {
      const error = Error(`Error posting data to ${url}`) as Error & {
        data?: unknown;
      };
      try {
        error.data = await response.json();
      } catch {
        error.data = null;
      }
      throw error;
    }

    const text = await response.text();
    if (!text) {
      return { data: null };
    }

    return { data: JSON.parse(text) };
  },

  async put(url: string, data: Record<string, any> = {}) {
    const response = await fetch(`${this.baseURL}${url}`, {
      method: 'PUT',
      headers: {
        ...this.headers,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(data),
    });

    if (await isSessionExpired(response)) return pendingForever<never>();

    if (!response.ok) {
      const error = Error(`Error puting data to ${url}`) as Error & {
        data?: unknown;
      };
      try {
        error.data = await response.json();
      } catch {
        error.data = null;
      }
      throw error;
    }

    const text = await response.text();
    if (!text) {
      return { data: null };
    }
    return { data: JSON.parse(text) };
  },

  async delete(url: string) {
    const response = await fetch(`${this.baseURL}${url}`, {
      method: 'DELETE',
      headers: {
        ...this.headers,
        'Content-Type': 'application/json',
      },
    });

    if (await isSessionExpired(response)) return pendingForever<void>();

    if (!response.ok) {
      throw new Error(`Error deleting data from ${url}`);
    }
    return;
  },
};

export const handleApiResponse = async <T>(apiCall: Promise<T>): Promise<T> => {
  try {
    const response = await apiCall;
    return response;
  } catch (error: unknown) {
    const message = (error as { message?: string })?.message;
    console.error('API call failed:', message || error);
    const err = new Error(`API call failed: ${message || 'Unknown error'}`) as Error & {
      cause?: unknown;
    };
    err.cause = error;
    throw err;
  }
};

export const handleMutationError: (error: unknown, action: string) => never = (
  error,
  action,
) => {
  const errorMessage =
    (error as { message?: string })?.message || 'An unknown error occurred';
  const err = new Error(`Failed to ${action}: ${errorMessage}`) as Error & {
    cause?: unknown;
  };
  err.cause = error;
  throw err;
};
