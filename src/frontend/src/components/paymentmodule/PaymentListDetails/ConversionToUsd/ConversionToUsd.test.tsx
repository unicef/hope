import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  fireEvent,
  renderWithProviders,
  screen,
  waitFor,
} from 'src/testUtils/testUtils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PaymentPlanStatusEnum } from '@restgenerated/models/PaymentPlanStatusEnum';
import { RestService } from '@restgenerated/services/RestService';
import { PERMISSIONS } from 'src/config/permissions';
import ConversionToUsd from './ConversionToUsd';

vi.mock('@components/core/withErrorBoundary', () => ({
  default: (Component) => Component,
}));

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({
    businessArea: 'afghanistan',
    programId: 'test-program',
    baseUrl: 'afghanistan/test-program',
  }),
}));

vi.mock('@hooks/useSnackBar', () => ({
  useSnackbar: () => ({
    showMessage: vi.fn(),
  }),
}));

vi.mock('@restgenerated/services/RestService', () => ({
  RestService: {
    restBusinessAreasProgramsPaymentPlansCustomExchangeRateCreate: vi.fn(() =>
      Promise.resolve({}),
    ),
    restBusinessAreasProgramsFollowUpInstructionsCustomExchangeRateCreate:
      vi.fn(() => Promise.resolve({})),
    restBusinessAreasProgramsPaymentPlansRetrieve: vi.fn(),
    restBusinessAreasProgramsFollowUpInstructionsRetrieve: vi.fn(),
    restBusinessAreasProgramsPaymentListsList: vi.fn(),
  },
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, string>) => {
      if (key === '1 USD = {{rate}} {{currency}}') {
        return `1 USD = ${params?.rate} ${params?.currency}`;
      }
      return key;
    },
  }),
}));

const baseOwner = {
  id: 'group-1',
  status: PaymentPlanStatusEnum.OPEN,
  currency: 'PLN',
  exchangeRate: '1.25000000',
  customExchangeRate: true,
  unoreExchangeRate: '2.00000000',
  version: 3,
} as const;

function renderComponent(
  overrides = {},
  permissions = [PERMISSIONS.PM_CUSTOM_EXCHANGE_RATE],
  ownerType: 'paymentPlan' | 'instruction' = 'paymentPlan',
) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });

  return renderWithProviders(
    <QueryClientProvider client={queryClient}>
      <ConversionToUsd
        owner={{ ...baseOwner, ...overrides }}
        ownerType={ownerType}
        permissions={permissions}
      />
    </QueryClientProvider>,
  );
}

describe('ConversionToUsd', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('prefills the custom exchange rate input and shows helper text', () => {
    renderComponent();

    const input = screen.getByRole('spinbutton') as HTMLInputElement;

    expect(
      screen.getByText('Enter the amount of local currency against 1 USD'),
    ).toBeTruthy();
    expect(input.value).toBe('1.25000000');
  });

  it('shows the applied rate separately from the latest UN rate', () => {
    renderComponent({
      currency: 'AFN',
      currencyVisionCode: 'AFN',
      exchangeRate: '70.00000000',
      customExchangeRate: false,
      unoreExchangeRate: '88.42000000',
    });

    expect(screen.getByText('FX Rate Applied')).toBeTruthy();
    expect(screen.getByText('1 USD = 70.00000000 AFN')).toBeTruthy();
    expect(screen.getByText('1 USD = 88.42000000 AFN')).toBeTruthy();
  });

  it('shows when no rate has been applied yet', () => {
    renderComponent({ exchangeRate: null });

    expect(screen.getByText('Not yet applied')).toBeTruthy();
  });

  it.each([PaymentPlanStatusEnum.LOCKED, PaymentPlanStatusEnum.IN_REVIEW])(
    'disables conversion controls in %s',
    (status) => {
      renderComponent({ status });

      const input = screen.getByRole('spinbutton') as HTMLInputElement;
      const applyButton = screen.getByRole('button', {
        name: 'Apply',
      }) as HTMLButtonElement;
      const unoreRadio = screen.getByRole('radio', {
        name: 'Use UNORE exchange rate',
      }) as HTMLInputElement;
      const customRadio = screen.getByRole('radio', {
        name: 'Custom exchange rate',
      }) as HTMLInputElement;

      expect(input.disabled).toBe(true);
      expect(applyButton.disabled).toBe(true);
      expect(unoreRadio.disabled).toBe(true);
      expect(customRadio.disabled).toBe(true);
    },
  );

  it('sets the custom exchange rate input to read-only without permission', () => {
    renderComponent({}, []);

    const input = screen.getByRole('spinbutton') as HTMLInputElement;

    expect(input.readOnly).toBe(true);
  });

  it('disables Apply while the owner rate is recalculating', () => {
    renderComponent({ backgroundActionStatus: 'RECALCULATING' });

    expect(
      (screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it('shows a recalculation error on the owner', () => {
    renderComponent({ backgroundActionStatus: 'RECALCULATING_ERROR' });

    expect(
      screen.getByText('Exchange rate recalculation failed. Please try again.'),
    ).toBeTruthy();
  });

  it('sends only the custom exchange rate when custom option is selected', async () => {
    renderComponent();

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(
        RestService.restBusinessAreasProgramsPaymentPlansCustomExchangeRateCreate,
      ).toHaveBeenCalledWith({
        businessAreaSlug: 'afghanistan',
        id: 'group-1',
        programCode: 'test-program',
        requestBody: {
          customExchangeRate: '1.25000000',
          version: 3,
        },
      });
    });
  });

  it('sends only the UNORE exchange rate when unore option is selected', async () => {
    renderComponent();

    fireEvent.click(
      screen.getByRole('radio', { name: 'Use UNORE exchange rate' }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(
        RestService.restBusinessAreasProgramsPaymentPlansCustomExchangeRateCreate,
      ).toHaveBeenCalledWith({
        businessAreaSlug: 'afghanistan',
        id: 'group-1',
        programCode: 'test-program',
        requestBody: {
          unoreExchangeRate: '2.00000000',
          version: 3,
        },
      });
    });
  });

  it('sends instruction rates to the instruction endpoint', async () => {
    renderComponent({}, [PERMISSIONS.PM_CUSTOM_EXCHANGE_RATE], 'instruction');

    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

    await waitFor(() => {
      expect(
        RestService.restBusinessAreasProgramsFollowUpInstructionsCustomExchangeRateCreate,
      ).toHaveBeenCalledWith({
        businessAreaSlug: 'afghanistan',
        id: 'group-1',
        programCode: 'test-program',
        requestBody: {
          customExchangeRate: '1.25000000',
          version: 3,
        },
      });
    });
  });
});
