import { renderWithProviders, screen } from 'src/testUtils/testUtils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ProgramStatusEnum } from '@restgenerated/models/ProgramStatusEnum';
import { RegistrationDataImportCreateDialog } from './RegistrationDataImportCreateDialog';

const programContext = vi.hoisted(() => ({
  value: { isActiveProgram: true, selectedProgram: null } as any,
}));

vi.mock('../../../programContext', () => ({
  useProgramContext: () => programContext.value,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const importButton = (): HTMLButtonElement =>
  screen
    .getAllByRole('button')
    .find(
      (el) => el.getAttribute('data-cy') === 'button-import',
    ) as HTMLButtonElement;

describe('RegistrationDataImportCreateDialog', () => {
  beforeEach(() => {
    programContext.value = { isActiveProgram: true, selectedProgram: null };
  });

  it('disables Import while no programme is in the context', () => {
    renderWithProviders(<RegistrationDataImportCreateDialog />);
    expect(importButton().disabled).toBe(true);
  });

  it('enables Import for an active programme that can import RDIs', () => {
    programContext.value = {
      isActiveProgram: true,
      selectedProgram: { canImportRdi: true, status: ProgramStatusEnum.ACTIVE },
    };
    renderWithProviders(<RegistrationDataImportCreateDialog />);
    expect(importButton().disabled).toBe(false);
  });
});
