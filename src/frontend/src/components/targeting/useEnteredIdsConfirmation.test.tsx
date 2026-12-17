import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { TestProviders } from 'src/testUtils/testProviders';
import { ConfirmationDialogProvider } from '@components/core/ConfirmationDialog';
import { RestService } from '@restgenerated/services/RestService';
import type { TargetingCriteria } from '@utils/targetingUtils';
import type { ReactElement } from 'react';
import { useEnteredIdsConfirmation } from './useEnteredIdsConfirmation';

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({ businessAreaSlug: 'afghanistan', programCode: 'PRG' }),
}));

vi.mock('src/programContext', () => ({
  useProgramContext: () => ({
    selectedProgram: {
      beneficiaryGroup: {
        groupLabel: 'Household',
        groupLabelPlural: 'Households',
        memberLabel: 'Individual',
      },
    },
  }),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(options?.[name])),
  }),
}));

vi.mock('@restgenerated/services/RestService', () => ({
  RestService: {
    restBusinessAreasProgramsTargetPopulationsCheckIdsCreate: vi.fn(),
  },
}));

const checkIdsMock = vi.mocked(
  RestService.restBusinessAreasProgramsTargetPopulationsCheckIdsCreate,
);

const onResult = vi.fn();

const criteriaWithIds: TargetingCriteria[] = [
  {
    householdIds: 'HH-1, HH-1, HH-9',
    individualIds: 'IND-2, IND-3',
    householdsFiltersBlocks: [],
    individualsFiltersBlocks: [],
  },
];

const Harness = ({
  criterias,
}: {
  criterias: TargetingCriteria[];
}): ReactElement => {
  const confirmEnteredIds = useEnteredIdsConfirmation();
  return (
    <button
      type="button"
      onClick={async () =>
        onResult(await confirmEnteredIds(criterias, 'IND-4'))
      }
    >
      save
    </button>
  );
};

const renderHarness = (criterias: TargetingCriteria[]) => {
  render(
    <ConfirmationDialogProvider>
      <Harness criterias={criterias} />
    </ConfirmationDialogProvider>,
    { wrapper: TestProviders },
  );
  fireEvent.click(screen.getByText('save'));
};

describe('useEnteredIdsConfirmation', () => {
  beforeEach(() => {
    checkIdsMock.mockReset();
    onResult.mockClear();
  });

  it('proceeds without checking when no IDs were entered', async () => {
    renderHarness([
      { householdsFiltersBlocks: [], individualsFiltersBlocks: [] },
    ]);

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(true));
    expect(checkIdsMock).not.toHaveBeenCalled();
  });

  it('proceeds without a dialog when every ID is included', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: [],
      invalid: [],
      withdrawn: [],
      excluded: [],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);

    renderHarness(criteriaWithIds);

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(true));
    expect(screen.queryByText('Some IDs will not be targeted')).toBeNull();
  });

  it('sends only the ID fields and the excluded IDs to the check', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: [],
      invalid: [],
      withdrawn: [],
      excluded: [],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);

    renderHarness(criteriaWithIds);

    await waitFor(() =>
      expect(checkIdsMock).toHaveBeenCalledWith({
        businessAreaSlug: 'afghanistan',
        programCode: 'PRG',
        requestBody: {
          rules: [
            { householdIds: 'HH-1, HH-1, HH-9', individualIds: 'IND-2, IND-3' },
          ],
          excludedIds: 'IND-4',
        },
      }),
    );
  });

  it('shows the count and IDs of every dropped category', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: ['HH-1'],
      invalid: ['HH-9'],
      withdrawn: ['IND-2'],
      excluded: ['IND-3'],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);

    renderHarness(criteriaWithIds);

    expect(await screen.findByText('1 duplicate ID(s).')).toBeTruthy();
    expect(
      screen.getByText('1 invalid ID(s) that do not exist in this programme.'),
    ).toBeTruthy();
    expect(
      screen.getByText(
        '1 withdrawn ID(s). The ID of a withdrawn Individual cannot be used to target their Household. If the Household is not withdrawn, it can still be targeted by its Household ID or by the ID of an active Individual.',
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        '1 ID(s) whose Household is listed in Excluded Target Population Entries. These Households will not be included.',
      ),
    ).toBeTruthy();
    expect(screen.getByText('IND-3')).toBeTruthy();
    expect(
      screen.getByText(
        'The IDs above will not be included in the targeting. 1 valid and active ID(s) remain (1 Household). Other filters and exclusion options still apply. Do you want to proceed?',
      ),
    ).toBeTruthy();
  });

  it('hides the withdrawn individual hint when only households are withdrawn', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: [],
      invalid: [],
      withdrawn: ['HH-9'],
      excluded: [],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);

    renderHarness(criteriaWithIds);

    expect(await screen.findByText('1 withdrawn ID(s).')).toBeTruthy();
    expect(
      screen.queryByText(/cannot be used to target their Household/),
    ).toBeNull();
  });

  it('proceeds when the user confirms the dialog', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: [],
      invalid: ['HH-9'],
      withdrawn: [],
      excluded: [],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);
    renderHarness(criteriaWithIds);

    fireEvent.click(await screen.findByText('Proceed'));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(true));
  });

  it('stops when the user cancels the dialog', async () => {
    checkIdsMock.mockResolvedValue({
      duplicate: [],
      invalid: ['HH-9'],
      withdrawn: [],
      excluded: [],
      included: ['HH-1'],
      includedHouseholds: ['HH-1'],
    } as never);
    renderHarness(criteriaWithIds);

    fireEvent.click(await screen.findByText('Cancel'));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(false));
  });
});
