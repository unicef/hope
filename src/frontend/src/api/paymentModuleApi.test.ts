import { afterEach, describe, expect, it, vi } from 'vitest';
import { bulkActionPaymentPlansManagerial } from './paymentModuleApi';

afterEach(() => vi.unstubAllGlobals());

describe('bulkActionPaymentPlansManagerial', () => {
  it('camelizes the bulk authorization summary', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: async () =>
        JSON.stringify({
          results: [
            {
              id: 'plan-1',
              unicef_id: 'PPG-001',
              name: 'North',
              program_code: 'north',
              currency_vision_code: 'AFN',
              custom_exchange_rate: false,
              authorization_rate_lookup_failed: false,
              authorization_rate_update: {
                original_rate: '70.00000000',
                latest_rate: '72.00000000',
                last_changed_on: '2026-12-01',
                original_total_usd: '10000.00',
                latest_total_usd: '9722.22',
                difference_usd: '-277.78',
              },
            },
          ],
        }),
    });
    vi.stubGlobal('fetch', fetchMock);

    const result = await bulkActionPaymentPlansManagerial({
      businessAreaSlug: 'afghanistan',
      ids: ['plan-1'],
      action: 'AUTHORIZE',
    });

    expect(result?.results[0].authorizationRateUpdate?.latestRate).toBe(
      '72.00000000',
    );
    expect(result?.results[0].currencyVisionCode).toBe('AFN');
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/rest/business-areas/afghanistan/payments/payment-plans-managerial/bulk-action/',
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it('returns null for the existing no-content bulk actions', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: true, text: async () => '' }),
    );

    const result = await bulkActionPaymentPlansManagerial({
      businessAreaSlug: 'afghanistan',
      ids: ['plan-1'],
      action: 'APPROVE',
    });

    expect(result).toBeNull();
  });
});
