import { renderWithProviders, screen } from 'src/testUtils/testUtils';
import { describe, expect, it, vi } from 'vitest';
import { AcceptanceProcessRow } from './AcceptanceProcessRow';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const acceptanceProcess = {
  actions: { approval: [], authorization: [], financeRelease: [], reject: [] },
  approvalNumberRequired: 1,
  authorizationNumberRequired: 1,
  financeReleaseNumberRequired: 1,
  rejectedOn: null,
  sentForClosureBy: 'Anna Nowak (Finance Officer)',
  sentForClosureDate: '2030-05-06T10:30:00Z',
} as any;

describe('AcceptanceProcessRow', () => {
  it('shows who sent the plan for closure before it is closed', () => {
    renderWithProviders(
      <AcceptanceProcessRow
        acceptanceProcess={acceptanceProcess}
        closure={null}
        showDivider={false}
      />,
    );

    expect(screen.getByTestId('sent-for-closure').textContent).toBe(
      'Sent for Financial Closure by Anna Nowak (Finance Officer) on 6 May 2030',
    );
    expect(screen.queryByTestId('finance-closure-card')).toBeNull();
  });

  it('shows who sent the plan for closure above who closed it', () => {
    renderWithProviders(
      <AcceptanceProcessRow
        acceptanceProcess={acceptanceProcess}
        closure={{
          closedBy: 'Jan Kowalski (Manager)',
          closedDate: '2030-05-08T10:30:00Z',
        }}
        showDivider={false}
      />,
    );

    const sentForClosure = screen.getByTestId('sent-for-closure');
    const closedBy = screen.getByTestId('finance-closure-card');
    expect(closedBy.textContent).toBe(
      'Closed by Jan Kowalski (Manager)on 8 May 2030',
    );
    expect(
      sentForClosure.compareDocumentPosition(closedBy) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('shows only who closed the plan when the closure sender is unknown', () => {
    renderWithProviders(
      <AcceptanceProcessRow
        acceptanceProcess={{
          ...acceptanceProcess,
          sentForClosureBy: '',
          sentForClosureDate: null,
        }}
        closure={{
          closedBy: 'Jan Kowalski (Manager)',
          closedDate: '2030-05-08T10:30:00Z',
        }}
        showDivider={false}
      />,
    );

    expect(screen.queryByTestId('sent-for-closure')).toBeNull();
    expect(screen.getByTestId('finance-closure-card')).toBeTruthy();
  });
});
