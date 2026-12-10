import { fireEvent, render, screen } from '@testing-library/react';
import type { PaymentPlanBulkAuthorizationResponse } from '@restgenerated/models/PaymentPlanBulkAuthorizationResponse';
import { describe, expect, it, vi } from 'vitest';
import { BulkAuthorizationSummaryDialog } from './BulkAuthorizationSummaryDialog';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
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
      authorizationRateUpdate: {
        originalRate: '70.00000000',
        latestRate: '72.00000000',
        lastChangedOn: '2026-12-01',
        originalTotalUsd: '10000.00',
        latestTotalUsd: '9722.22',
        differenceUsd: '-277.78',
      },
    },
    {
      id: 'plan-2',
      unicefId: 'PPG-002',
      name: 'South',
      programCode: 'south',
      currencyVisionCode: 'AFN',
      customExchangeRate: false,
      authorizationRateLookupFailed: true,
      authorizationRateUpdate: null,
    },
    {
      id: 'plan-3',
      unicefId: 'PPG-003',
      name: 'East',
      programCode: 'east',
      currencyVisionCode: 'AFN',
      customExchangeRate: false,
      authorizationRateLookupFailed: false,
      authorizationRateUpdate: null,
    },
    {
      id: 'plan-4',
      unicefId: 'PPG-004',
      name: 'West',
      programCode: 'west',
      currencyVisionCode: 'AFN',
      customExchangeRate: true,
      authorizationRateLookupFailed: false,
      authorizationRateUpdate: null,
    },
  ],
};

describe('BulkAuthorizationSummaryDialog', () => {
  it('shows every plan and its rate outcome in one dialog', () => {
    const onClose = vi.fn();
    render(
      <BulkAuthorizationSummaryDialog summary={summary} onClose={onClose} />,
    );

    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    expect(screen.getByText('Authorized Payment Plans: 4')).not.toBeNull();
    expect(screen.getByText('Rates updated: 1')).not.toBeNull();
    expect(screen.getByText('Rate checks unavailable: 1')).not.toBeNull();
    expect(screen.getByText('Rates unchanged: 1')).not.toBeNull();
    expect(screen.getByText('Custom rates: 1')).not.toBeNull();
    expect(screen.getByText('PPG-001 — North')).not.toBeNull();
    expect(screen.getByText('PPG-002 — South')).not.toBeNull();
    expect(screen.getByText('PPG-003 — East')).not.toBeNull();
    expect(screen.getByText('PPG-004 — West')).not.toBeNull();
    expect(screen.getByText(/Original USD total:/).textContent).toContain(
      'USD 10,000.00',
    );
    expect(screen.getByText(/Latest USD total:/).textContent).toContain(
      'USD 9,722.22',
    );
    expect(
      screen.getByText(/Difference in total USD amount:/).textContent,
    ).toContain('-USD 277.78');
    expect(
      screen.getByText(/The latest UN exchange rate could not be checked/),
    ).not.toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalledOnce();
  });
});
