import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import type { PaymentListList } from '@restgenerated/models/PaymentListList';
import { PaymentListStatusEnum } from '@restgenerated/models/PaymentListStatusEnum';
import { TestProviders } from 'src/testUtils/testProviders';
import { formatCurrencyWithSymbol } from '@utils/utils';
import { PaymentListTableRow } from './PaymentListTableRow';

function renderTotals(totals: Partial<PaymentListList>) {
  const paymentList = {
    id: 'list-1',
    status: PaymentListStatusEnum.OPEN,
    currency: 'USD',
    ...totals,
  } as PaymentListList;

  render(
    <MemoryRouter>
      <table>
        <tbody>
          <PaymentListTableRow
            paymentList={paymentList}
            canViewDetails={false}
          />
        </tbody>
      </table>
    </MemoryRouter>,
    { wrapper: TestProviders },
  );

  return screen
    .getAllByRole('cell')
    .slice(2, 6)
    .map((cell) => cell.textContent);
}

describe('PaymentListTableRow', () => {
  it('shows a dash for missing totals rather than a zero amount', () => {
    expect(
      renderTotals({
        totalEntitledQuantity: null,
        totalUndeliveredQuantity: null,
        totalDeliveredQuantity: null,
      }),
    ).toEqual(['-', '-', '-', '-']);
  });

  it('keeps zero households and a zero amount distinct from missing values', () => {
    expect(
      renderTotals({
        totalHouseholdsCount: 0,
        totalEntitledQuantity: '12.50',
        totalUndeliveredQuantity: '0.00',
      }),
    ).toEqual([
      '0',
      formatCurrencyWithSymbol(12.5, 'USD'),
      formatCurrencyWithSymbol(0, 'USD'),
      '-',
    ]);
  });
});
