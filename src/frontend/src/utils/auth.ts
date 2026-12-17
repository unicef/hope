// DRF's `NotAuthenticated` detail. Older backends answer it with a 403 instead of a 401.
export const NOT_AUTHENTICATED_DETAIL =
  'Authentication credentials were not provided.';

/** True when the backend rejected the request because there is no valid session. */
export function isUnauthenticatedResponse(
  status: number | undefined,
  content: unknown,
): boolean {
  if (status === 401) return true;
  return (
    status === 403 &&
    (content as { detail?: unknown } | null | undefined)?.detail ===
      NOT_AUTHENTICATED_DETAIL
  );
}

let redirecting = false;

/**
 * Send the browser to the login page, coming back to the current path afterwards.
 * Parallel requests all fail at once when the session expires, so only the first one redirects.
 */
export function redirectToLogin(): void {
  // Never reload the login page onto itself.
  if (redirecting || window.location.pathname.startsWith('/login')) return;
  redirecting = true;
  const pathWithQuery = window.location.pathname + window.location.search;
  let next = '';
  if (
    pathWithQuery &&
    pathWithQuery.startsWith('/') &&
    !pathWithQuery.startsWith('//')
  ) {
    next = `?next=${encodeURIComponent(pathWithQuery)}`;
  }
  window.location.assign(`/login/${next}`);
}

/**
 * Stand-in result for a request whose session has expired. It never settles, so callers
 * neither render the failure (e.g. a 404 page) nor race the redirect to the login page.
 */
export function pendingForever<T>(): Promise<T> {
  return new Promise<T>(() => {});
}

/** Test-only: forget that a redirect already happened. */
export function resetLoginRedirectForTests(): void {
  redirecting = false;
}
