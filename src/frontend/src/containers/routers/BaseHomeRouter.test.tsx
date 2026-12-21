import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { RestService } from '@restgenerated/index';
import { ApiError } from '@restgenerated/core/ApiError';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { BaseHomeRouter } from './BaseHomeRouter';

const state = vi.hoisted(() => ({
  programId: 'prog-1',
  selectedProgram: null as any,
}));

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({
    businessArea: 'afghanistan',
    programCode: state.programId,
    programId: state.programId,
    isAllPrograms: state.programId === 'all',
  }),
}));

vi.mock('src/programContext', () => ({
  useProgramContext: () => ({ selectedProgram: state.selectedProgram }),
}));

// The AppBar renders only after the profile has loaded, so it marks the end of that spinner.
vi.mock('@components/core/AppBar', () => ({
  AppBar: () => <div>app bar</div>,
}));
vi.mock('@components/core/Drawer/Drawer', () => ({ Drawer: () => null }));

vi.mock('@restgenerated/index', () => ({
  RestService: {
    restBusinessAreasUsersProfileRetrieve: vi.fn().mockResolvedValue({
      businessAreas: [{ slug: 'afghanistan' }],
      effectiveTimezone: 'UTC',
    }),
  },
}));

const ErrorPage = () => {
  const navigate = useNavigate();
  return (
    <div>
      error page
      <button type="button" onClick={() => navigate(-1)}>
        back
      </button>
    </div>
  );
};

const renderRouter = (initialEntries: string[] = ['/']) =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter
        initialEntries={initialEntries}
        initialIndex={initialEntries.length - 1}
      >
        <Routes>
          <Route element={<BaseHomeRouter />}>
            <Route index element={<div>page content</div>} />
          </Route>
          <Route path="/404" element={<div>not found page</div>} />
          <Route path="/error" element={<ErrorPage />} />
          <Route path="/prev" element={<div>previous page</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('BaseHomeRouter', () => {
  beforeEach(() => {
    state.programId = 'prog-1';
    state.selectedProgram = null;
  });

  it('holds the page while the programme context is not loaded yet', async () => {
    renderRouter();
    expect(await screen.findByText('app bar')).toBeTruthy();
    expect(screen.getByRole('progressbar')).toBeTruthy();
    expect(screen.queryByText('page content')).toBeNull();
  });

  it('holds the page while the context still has the previous programme', async () => {
    state.selectedProgram = { code: 'prog-0' };
    renderRouter();
    expect(await screen.findByText('app bar')).toBeTruthy();
    expect(screen.getByRole('progressbar')).toBeTruthy();
    expect(screen.queryByText('page content')).toBeNull();
  });

  it('renders the page once the context matches the URL programme', async () => {
    state.selectedProgram = { code: 'prog-1' };
    renderRouter();
    expect(await screen.findByText('page content')).toBeTruthy();
  });

  it('renders the page for All Programmes without waiting for the context', async () => {
    state.programId = 'all';
    renderRouter();
    expect(await screen.findByText('page content')).toBeTruthy();
  });

  const profileFailsWith = (status: number): void => {
    vi.mocked(
      RestService.restBusinessAreasUsersProfileRetrieve,
    ).mockRejectedValueOnce(
      new ApiError(
        { method: 'GET', url: '/profile' },
        { url: '/profile', ok: false, status, statusText: '', body: {} },
        'failed',
      ),
    );
  };

  it('shows the 404 page when the profile is not found', async () => {
    profileFailsWith(404);
    renderRouter();
    expect(await screen.findByText('not found page')).toBeTruthy();
  });

  it('shows the error page, not 404, when the profile fails otherwise', async () => {
    profileFailsWith(500);
    renderRouter();
    expect(await screen.findByText('error page')).toBeTruthy();
    expect(screen.queryByText('not found page')).toBeNull();
  });

  it('shows the 404 page for a business area the user has no access to', async () => {
    vi.mocked(
      RestService.restBusinessAreasUsersProfileRetrieve,
    ).mockResolvedValueOnce({
      businessAreas: [{ slug: 'ukraine' }],
      effectiveTimezone: 'UTC',
    } as never);
    renderRouter();
    expect(await screen.findByText('not found page')).toBeTruthy();
  });

  it('replaces the failed page in history, so Back skips it', async () => {
    profileFailsWith(500);
    renderRouter(['/prev', '/']);
    fireEvent.click(await screen.findByText('back'));
    expect(await screen.findByText('previous page')).toBeTruthy();
  });
});
