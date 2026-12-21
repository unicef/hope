/** True when the backend rejected the request because there is no valid session. */
export const isUnauthenticatedResponse = (
  status: number | undefined,
): boolean => status === 401;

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
