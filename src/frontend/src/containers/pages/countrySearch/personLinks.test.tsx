import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import INDDataTable from './INDdataTable';
import GRVDataTable from './GRVdataTable';
import PaymentsDataTable from './PaymentsDataTable';
import { getPersonDetailsPath, isSocialWorkerProgram } from './personPaths';

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({
    baseUrl: 'afghanistan/programs/all',
    businessArea: 'afghanistan',
    businessAreaSlug: 'afghanistan',
    programCode: 'all',
    programId: 'all',
    isAllPrograms: true,
    isGlobal: false,
  }),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const renderInRouter = (ui: React.ReactElement) =>
  render(<MemoryRouter>{ui}</MemoryRouter>);

const hrefOf = (text: string) =>
  screen.getByText(text).closest('a')?.getAttribute('href');

describe('personPaths', () => {
  it('builds people/ path for People programmes', () => {
    expect(getPersonDetailsPath('afg', 'P1', 'id-1', true)).toBe(
      '/afg/programs/P1/population/people/id-1',
    );
  });

  it('builds individuals/ path otherwise', () => {
    expect(getPersonDetailsPath('afg', 'P1', 'id-1', false)).toBe(
      '/afg/programs/P1/population/individuals/id-1',
    );
  });

  it('treats a missing flag as a standard programme', () => {
    expect(isSocialWorkerProgram({})).toBe(false);
    expect(isSocialWorkerProgram(undefined)).toBe(false);
    expect(isSocialWorkerProgram({ isSocialWorkerProgram: true })).toBe(true);
  });
});

describe('INDDataTable', () => {
  it('links People rows to people/ and hides household link', () => {
    const indData = {
      count: 2,
      results: [
        {
          id: 'ind-social',
          unicefId: 'IND-SOCIAL',
          fullName: 'Social Person',
          household: { id: 'hh-social', unicefId: 'HH-SOCIAL' },
          program: {
            id: 'p1',
            name: 'People prog',
            code: 'PPL1',
            isSocialWorkerProgram: true,
          },
        },
        {
          id: 'ind-std',
          unicefId: 'IND-STD',
          fullName: 'Std Person',
          household: { id: 'hh-std', unicefId: 'HH-STD' },
          program: {
            id: 'p2',
            name: 'Std prog',
            code: 'STD1',
            isSocialWorkerProgram: false,
          },
        },
      ],
    } as any;
    renderInRouter(<INDDataTable indData={indData} />);

    expect(hrefOf('IND-SOCIAL')).toBe(
      '/afghanistan/programs/PPL1/population/people/ind-social',
    );
    expect(screen.queryByText('HH-SOCIAL')).toBeNull();
    expect(hrefOf('IND-STD')).toBe(
      '/afghanistan/programs/STD1/population/individuals/ind-std',
    );
    expect(hrefOf('HH-STD')).toBe(
      '/afghanistan/programs/STD1/population/household/hh-std',
    );
  });
});

describe('GRVDataTable', () => {
  it('links People rows to people/ and hides household link', () => {
    const grvData = {
      count: 2,
      results: [
        {
          id: 'grv-1',
          unicefId: 'GRV-1',
          category: 1,
          programs: [
            {
              id: 'p1',
              name: 'People prog',
              code: 'PPL1',
              isSocialWorkerProgram: true,
            },
          ],
          householdId: 'hh-social',
          householdUnicefId: 'HH-SOCIAL',
          individualId: 'ind-social',
          individualUnicefId: 'IND-SOCIAL',
        },
        {
          id: 'grv-2',
          unicefId: 'GRV-2',
          category: 1,
          programs: [
            {
              id: 'p2',
              name: 'Std prog',
              code: 'STD1',
              isSocialWorkerProgram: false,
            },
          ],
          householdId: 'hh-std',
          householdUnicefId: 'HH-STD',
          individualId: 'ind-std',
          individualUnicefId: 'IND-STD',
        },
      ],
    } as any;
    renderInRouter(<GRVDataTable grvData={grvData} />);

    expect(hrefOf('IND-SOCIAL')).toBe(
      '/afghanistan/programs/PPL1/population/people/ind-social',
    );
    expect(screen.queryByText('HH-SOCIAL')).toBeNull();
    expect(hrefOf('IND-STD')).toBe(
      '/afghanistan/programs/STD1/population/individuals/ind-std',
    );
    expect(hrefOf('HH-STD')).toBe(
      '/afghanistan/programs/STD1/population/household/hh-std',
    );
  });
});

describe('PaymentsDataTable', () => {
  it('links People rows to people/ and hides household link', () => {
    const paymentsData = {
      count: 2,
      results: [
        {
          id: 'pay-1',
          unicefId: 'PAY-1',
          programName: 'People prog',
          programCode: 'PPL1',
          parentId: 'pp-1',
          parentUnicefId: 'PP-1',
          householdId: 'hh-social',
          householdUnicefId: 'HH-SOCIAL',
          hohId: 'ind-social',
          hohUnicefId: 'IND-SOCIAL',
          hohFullName: 'Social Person',
          isSocialWorkerProgram: true,
        },
        {
          id: 'pay-2',
          unicefId: 'PAY-2',
          programName: 'Std prog',
          programCode: 'STD1',
          parentId: 'pp-2',
          parentUnicefId: 'PP-2',
          householdId: 'hh-std',
          householdUnicefId: 'HH-STD',
          hohId: 'ind-std',
          hohUnicefId: 'IND-STD',
          hohFullName: 'Std Person',
          isSocialWorkerProgram: false,
        },
      ],
    } as any;
    renderInRouter(<PaymentsDataTable paymentsData={paymentsData} />);

    expect(hrefOf('IND-SOCIAL')).toBe(
      '/afghanistan/programs/PPL1/population/people/ind-social',
    );
    expect(screen.queryByText('HH-SOCIAL')).toBeNull();
    expect(hrefOf('IND-STD')).toBe(
      '/afghanistan/programs/STD1/population/individuals/ind-std',
    );
    expect(hrefOf('HH-STD')).toBe(
      '/afghanistan/programs/STD1/population/household/hh-std',
    );
  });
});
