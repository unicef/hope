import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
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

const renderRouter = () =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <MemoryRouter>
        <Routes>
          <Route element={<BaseHomeRouter />}>
            <Route index element={<div>page content</div>} />
          </Route>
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
});
