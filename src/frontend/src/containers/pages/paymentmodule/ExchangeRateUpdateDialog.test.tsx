import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import {
  ExchangeRateLookupFailureDialog,
  ExchangeRateUpdateDialog,
} from './ExchangeRateUpdateDialog';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

it('shows both rates, totals, and the difference, then closes', () => {
  const onClose = vi.fn();

  render(
    <ExchangeRateUpdateDialog
      rateUpdate={{
        originalRate: '70.00000000',
        latestRate: '72.00000000',
        lastChangedOn: '2026-10-10',
        originalTotalUsd: '10000.00',
        latestTotalUsd: '9722.22',
        differenceUsd: '-277.78',
      }}
      currencyVisionCode="AFN"
      onClose={onClose}
    />,
  );

  expect(screen.getByText('Exchange Rate Updated')).toBeTruthy();
  expect(screen.getByText('1 USD = 70 AFN')).toBeTruthy();
  expect(screen.getByText('1 USD = 72 AFN')).toBeTruthy();
  expect(screen.getByText(/USD 10,000\.00/)).toBeTruthy();
  expect(screen.getByText(/USD 9,722\.22/)).toBeTruthy();
  expect(screen.getByText(/-USD 277\.78/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(onClose).toHaveBeenCalledOnce();
});

it('shows Date unavailable for an older rate without a recorded date', () => {
  render(
    <ExchangeRateUpdateDialog
      rateUpdate={{
        originalRate: '70.00000000',
        latestRate: '72.00000000',
        lastChangedOn: null,
        originalTotalUsd: '10000.00',
        latestTotalUsd: '9722.22',
        differenceUsd: '-277.78',
      }}
      currencyVisionCode="AFN"
      onClose={vi.fn()}
    />,
  );

  expect(screen.getByText(/Date unavailable/)).toBeTruthy();
});

it('explains a missing original rate without showing a rate or date', () => {
  render(
    <ExchangeRateUpdateDialog
      rateUpdate={{
        originalRate: null,
        latestRate: '72.00000000',
        lastChangedOn: null,
        originalTotalUsd: '10000.00',
        latestTotalUsd: '9722.22',
        differenceUsd: '-277.78',
      }}
      currencyVisionCode="AFN"
      onClose={vi.fn()}
    />,
  );

  expect(screen.getByText('No previous rate recorded')).toBeTruthy();
  expect(
    screen.getByText(/No exchange rate was recorded before authorization/),
  ).toBeTruthy();
  expect(screen.getByText('1 USD = 72 AFN')).toBeTruthy();
  expect(screen.getByText(/USD 10,000\.00/)).toBeTruthy();
  expect(screen.queryByText(/1 USD = None/)).toBeNull();
  expect(screen.queryByText(/Rate last changed on/)).toBeNull();
});

it('explains that authorization used the applied rate when the lookup failed', () => {
  render(<ExchangeRateLookupFailureDialog open onClose={vi.fn()} />);

  expect(screen.getByText('UN Exchange Rate Check Unavailable')).toBeTruthy();
  expect(
    screen.getByText(
      /Authorization proceeded using the currently applied rate/,
    ),
  ).toBeTruthy();
});
