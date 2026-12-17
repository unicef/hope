import type { Mock } from 'vitest';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { request } from '@restgenerated/core/request';
import { OpenAPI } from '@restgenerated/core/OpenAPI';
import { ApiError } from '@restgenerated/core/ApiError';
import { api } from '@api/api';
import {
  NOT_AUTHENTICATED_DETAIL,
  isUnauthenticatedResponse,
  redirectToLogin,
  resetLoginRedirectForTests,
} from './auth';

const originalLocation = window.location;
let assignSpy: Mock<(url: string) => void>;
let hrefSetter: Mock<(url: string) => void>;

const setLocation = (pathname: string, search = ''): void => {
  assignSpy = vi.fn<(url: string) => void>();
  hrefSetter = vi.fn<(url: string) => void>();
  Object.defineProperty(window, 'location', {
    value: {
      pathname,
      search,
      assign: assignSpy,
      set href(value: string) {
        hrefSetter(value);
      },
    },
    writable: true,
  });
};

const mockFetch = (status: number, body: unknown): void => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(body === undefined ? null : JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json' },
        }),
      ),
    ),
  );
};

const PENDING = Symbol('pending');
// A promise that would settle does so within a few macrotasks here (mocked fetch).
const settleOrPending = async (promise: Promise<unknown>): Promise<unknown> =>
  Promise.race([
    promise.then(
      (value) => ({ resolved: value }),
      (error) => ({ rejected: error }),
    ),
    new Promise((resolve) => setTimeout(() => resolve(PENDING), 50)),
  ]);

const restGet = (): Promise<unknown> =>
  request(OpenAPI, { method: 'GET', url: '/api/rest/thing/' });

beforeEach(() => {
  resetLoginRedirectForTests();
  setLocation('/afghanistan/programs/p1/details', '?tab=2');
});

afterEach(() => {
  vi.unstubAllGlobals();
  Object.defineProperty(window, 'location', {
    value: originalLocation,
    writable: true,
  });
});

describe('isUnauthenticatedResponse', () => {
  it('treats 401 as unauthenticated', () => {
    expect(isUnauthenticatedResponse(401, undefined)).toBe(true);
  });

  it('treats 403 with the not-authenticated detail as unauthenticated', () => {
    expect(
      isUnauthenticatedResponse(403, { detail: NOT_AUTHENTICATED_DETAIL }),
    ).toBe(true);
  });

  it('does not treat a permission 403 as unauthenticated', () => {
    expect(
      isUnauthenticatedResponse(403, { detail: 'Permission Denied' }),
    ).toBe(false);
    expect(isUnauthenticatedResponse(404, undefined)).toBe(false);
  });
});

describe('redirectToLogin', () => {
  it('goes to login with the current path as next', () => {
    redirectToLogin();
    expect(assignSpy).toHaveBeenCalledWith(
      `/login/?next=${encodeURIComponent('/afghanistan/programs/p1/details?tab=2')}`,
    );
  });

  it('redirects only once for parallel failures', () => {
    redirectToLogin();
    redirectToLogin();
    expect(assignSpy).toHaveBeenCalledTimes(1);
  });

  it('does not redirect when already on the login page', () => {
    setLocation('/login/', '?next=%2Fx');
    redirectToLogin();
    expect(assignSpy).not.toHaveBeenCalled();
  });

  it('drops a protocol-relative path from next', () => {
    setLocation('//evil.example/x');
    redirectToLogin();
    expect(assignSpy).toHaveBeenCalledWith('/login/');
  });
});

describe('generated REST client on an expired session', () => {
  it('redirects to login on 401 and never settles', async () => {
    mockFetch(401, { detail: NOT_AUTHENTICATED_DETAIL });
    expect(await settleOrPending(restGet())).toBe(PENDING);
    expect(assignSpy).toHaveBeenCalledTimes(1);
  });

  it('redirects to login on the legacy 403 and never settles', async () => {
    mockFetch(403, { detail: NOT_AUTHENTICATED_DETAIL });
    expect(await settleOrPending(restGet())).toBe(PENDING);
    expect(assignSpy).toHaveBeenCalledTimes(1);
  });

  it('still sends a permission 403 to access-denied and rejects', async () => {
    mockFetch(403, {
      detail: 'Permission Denied',
      required_permissions: ['PROGRAMME_VIEW_LIST_AND_DETAILS'],
    });
    const result = (await settleOrPending(restGet())) as {
      rejected?: unknown;
    };
    expect(result.rejected).toBeInstanceOf(ApiError);
    expect(hrefSetter).toHaveBeenCalledWith(
      expect.stringContaining('/access-denied?required_permissions='),
    );
    expect(assignSpy).not.toHaveBeenCalled();
  });

  it('rejects a 404 without redirecting', async () => {
    mockFetch(404, { detail: 'Not found.' });
    const result = (await settleOrPending(restGet())) as {
      rejected?: ApiError;
    };
    expect(result.rejected?.status).toBe(404);
    expect(assignSpy).not.toHaveBeenCalled();
  });
});

describe('api.ts client on an expired session', () => {
  it.each([
    ['get', () => api.get('thing/')],
    ['post', () => api.post('thing/', {})],
    ['put', () => api.put('thing/', {})],
    ['delete', () => api.delete('thing/')],
  ])('%s redirects to login and never settles', async (_name, call) => {
    mockFetch(401, { detail: NOT_AUTHENTICATED_DETAIL });
    expect(await settleOrPending(call())).toBe(PENDING);
    expect(assignSpy).toHaveBeenCalledTimes(1);
  });

  it('still rejects on other errors', async () => {
    mockFetch(500, { detail: 'boom' });
    const result = (await settleOrPending(api.get('other/'))) as {
      rejected?: unknown;
    };
    expect(result.rejected).toBeInstanceOf(Error);
    expect(assignSpy).not.toHaveBeenCalled();
  });
});
