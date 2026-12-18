import { render, screen, waitFor } from '@testing-library/react';
import { RestService } from '@restgenerated/index';
import { TestProviders } from 'src/testUtils/testProviders';
import { Formik } from 'formik';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EditHouseholdDataChange from './EditHouseholdDataChange';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('@hooks/useBaseUrl', () => ({
  useBaseUrl: () => ({ businessArea: 'afghanistan', programId: 'PRG1' }),
}));

vi.mock('src/programContext', () => ({
  useProgramContext: () => ({
    selectedProgram: { beneficiaryGroup: { groupLabel: 'Household' } },
  }),
}));

// restQueryKey builds query keys from the fetcher's name, so each mock keeps its
// own name; otherwise the household and members queries would share a cache entry.
vi.mock('@restgenerated/index', () => {
  const named = (name: string) =>
    Object.defineProperty(vi.fn(), 'name', { value: name });
  return {
    RestService: Object.fromEntries(
      [
        'restChoicesIndividualsRetrieve',
        'restBusinessAreasGrievanceTicketsAllEditHouseholdFieldsAttributesList',
        'restBusinessAreasProgramsHouseholdsRetrieve',
        'restBusinessAreasProgramsHouseholdsMembersList',
      ].map((name) => [name, named(name)]),
    ),
  };
});

const mocked = (fn: unknown) => fn as ReturnType<typeof vi.fn>;

const member = (id: string, role: string | null) => ({
  id,
  fullName: `Member ${id}`,
  role,
});

const renderWithMembers = (members: ReturnType<typeof member>[]) => {
  mocked(
    RestService.restBusinessAreasProgramsHouseholdsMembersList,
  ).mockResolvedValue({ results: members });
  const setRoles = vi.fn();
  render(
    <MemoryRouter>
      <Formik
        initialValues={{
          selectedHousehold: { id: 'hh-1' },
          householdDataUpdateFields: [],
          roles: [],
        }}
        onSubmit={vi.fn()}
      >
        {({ values, setFieldValue }) => (
          <EditHouseholdDataChange
            values={values}
            setFieldValue={(name: string, value: unknown) => {
              if (name === 'roles') setRoles(value);
              return setFieldValue(name, value);
            }}
          />
        )}
      </Formik>
    </MemoryRouter>,
    { wrapper: TestProviders },
  );
  return setRoles;
};

describe('EditHouseholdDataChange', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocked(RestService.restChoicesIndividualsRetrieve).mockResolvedValue({
      roleChoicesForGrievance: [],
    });
    mocked(
      RestService.restBusinessAreasGrievanceTicketsAllEditHouseholdFieldsAttributesList,
    ).mockResolvedValue([]);
    mocked(
      RestService.restBusinessAreasProgramsHouseholdsRetrieve,
    ).mockResolvedValue({ id: 'hh-1', rolesInHousehold: [] });
  });

  it('leaves roles empty when no member has a role', async () => {
    const setRoles = renderWithMembers([member('ind-1', null)]);

    await screen.findByTestId('button-add-new-role');
    expect(setRoles).not.toHaveBeenCalled();
    expect(document.querySelector('[name="roles.0.newRole"]')).toBeNull();
  });

  it('lists the members that hold a role', async () => {
    const setRoles = renderWithMembers([
      member('ind-1', 'PRIMARY'),
      member('ind-2', null),
    ]);

    await waitFor(() =>
      expect(document.querySelector('[name="roles.0.newRole"]')).not.toBeNull(),
    );
    expect(setRoles).toHaveBeenCalledTimes(1);
    expect(setRoles).toHaveBeenCalledWith([
      { individual: 'ind-1', newRole: '' },
    ]);
    expect(document.querySelector('[name="roles.1.newRole"]')).toBeNull();
  });
});
