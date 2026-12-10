import { fireEvent, render, screen } from '@testing-library/react';
import type { PaginatedPaymentPlanManagerialList } from '@restgenerated/models/PaginatedPaymentPlanManagerialList';
import type { PaymentPlanBulkAuthorizationResponse } from '@restgenerated/models/PaymentPlanBulkAuthorizationResponse';
import { MemoryRouter } from 'react-router-dom';
import { TestProviders } from 'src/testUtils/testProviders';
import { describe, expect, it, vi } from 'vitest';
import type { BulkActionMutation } from './types';
import { AuthorizationSection } from './AuthorizationSection';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({ businessArea: 'afghanistan' }),
}));

vi.mock('src/programContext', () => ({
  useProgramContext: () => ({ isActiveProgram: true }),
}));

const summary: PaymentPlanBulkAuthorizationResponse = {
  results: [
    {
      id: 'plan-1',
      unicefId: 'PPG-001',
      name: 'North',
      programCode: 'north',
      currencyVisionCode: 'AFN',
      customExchangeRate: false,
      authorizationRateLookupFailed: false,
      authorizationRateUpdate: null,
    },
  ],
};

describe('AuthorizationSection', () => {
  it('shows one summary after bulk authorization completes', async () => {
    const mutateAsync = vi.fn().mockResolvedValue(summary);
    const data = {
      count: 1,
      results: [
        {
          id: 'plan-1',
          unicefId: 'PPG-001',
          name: 'North',
          program: 'Cash Programme',
          programCode: 'north',
          lastApprovalProcessDate: '2026-12-01T10:00:00Z',
          lastApprovalProcessBy: 'Approver',
        },
      ],
    } as unknown as PaginatedPaymentPlanManagerialList;

    render(
      <MemoryRouter>
        <AuthorizationSection
          selectedAuthorized={['plan-1']}
          setSelectedAuthorized={vi.fn()}
          handleSelect={vi.fn()}
          handleSelectAll={vi.fn()}
          inAuthorizationData={data}
          bulkAction={{ mutateAsync } as BulkActionMutation}
        />
      </MemoryRouter>,
      { wrapper: TestProviders },
    );

    fireEvent.click(screen.getByTestId('authorize-button'));
    fireEvent.click(screen.getByTestId('button-save'));

    expect(
      await screen.findByText('Bulk authorization completed'),
    ).not.toBeNull();
    expect(screen.getByText('PPG-001 — North')).not.toBeNull();
    expect(mutateAsync).toHaveBeenCalledWith({
      ids: ['plan-1'],
      action: 'AUTHORIZE',
      comment: '',
    });
  });
});
