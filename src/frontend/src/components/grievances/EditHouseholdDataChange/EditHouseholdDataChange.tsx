import type { ReactElement } from 'react';
import React, { useEffect } from 'react';
import { Button, Grid, Typography } from '@mui/material';
import { Field, FieldArray } from 'formik';
import { FormikSelectField } from '@shared/Formik/FormikSelectField';
import { AddCircleOutlined, Delete } from '@mui/icons-material';
import Tooltip from '@mui/material/Tooltip';
import { useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { LoadingComponent } from '@core/LoadingComponent';
import { Title } from '@core/Title';
import { EditHouseholdDataChangeFieldRow } from './EditHouseholdDataChangeFieldRow';
import { useProgramContext } from 'src/programContext';
import withErrorBoundary from '@components/core/withErrorBoundary';
import { DarkGrey } from '@components/grievances/LookUps/LookUpStyles';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { RestService } from '@restgenerated/index';
import { restQueryKey } from '@utils/queryKeys';
import type { HouseholdDetail } from '@restgenerated/models/HouseholdDetail';
import { useQuery } from '@tanstack/react-query';
import { roleDisplayMap } from '@components/grievances/utils/createGrievanceUtils';
import {
  ResponsiveGrid,
  ResponsiveGridContainer,
  responsiveValue,
} from 'src/responsive';

export interface EditHouseholdDataChangeProps {
  values;
  setFieldValue;
  programCode?: string;
}

function EditHouseholdDataChange({
  values,
  setFieldValue,
  programCode,
}: EditHouseholdDataChangeProps): ReactElement {
  const { businessArea, programId } = useBaseUrl();

  const dynamicProgramCode =
    programCode ||
    (programId !== 'all'
      ? programId
      : (typeof values.selectedHousehold === 'object' &&
          values.selectedHousehold?.program?.code) ||
        (typeof values.selectedHousehold === 'object' &&
          values.selectedHousehold?.programCode) ||
        (typeof values.selectedIndividual === 'object' &&
          values.selectedIndividual?.program?.code) ||
        (typeof values.selectedIndividual === 'object' &&
          values.selectedIndividual?.programCode));

  const { data: individualsChoices } = useQuery({
    queryKey: restQueryKey(RestService.restChoicesIndividualsRetrieve),
    queryFn: () => RestService.restChoicesIndividualsRetrieve(),
    enabled: Boolean(businessArea),
  });
  const roleChoices = individualsChoices?.roleChoicesForGrievance || [];
  const { t } = useTranslation();
  const location = useLocation();
  const { selectedProgram } = useProgramContext();
  const beneficiaryGroup = selectedProgram?.beneficiaryGroup;
  const isEditTicket = location.pathname.includes('edit-ticket');
  const household: HouseholdDetail = values.selectedHousehold;

  const { data: householdFieldsData, isLoading: householdFieldsLoading } =
    useQuery({
      queryKey: restQueryKey(
        RestService.restBusinessAreasGrievanceTicketsAllEditHouseholdFieldsAttributesList,
        { businessAreaSlug: businessArea },
      ),
      queryFn: () =>
        RestService.restBusinessAreasGrievanceTicketsAllEditHouseholdFieldsAttributesList(
          {
            businessAreaSlug: businessArea,
          },
        ),
      enabled: Boolean(businessArea),
    });

  const fullHouseholdParams = {
    businessAreaSlug: businessArea,
    id: household.id,
    programCode: dynamicProgramCode,
  };
  const {
    data: fullHousehold,
    isLoading: fullHouseholdLoading,
    refetch: refetchHousehold,
  } = useQuery<HouseholdDetail>({
    queryKey: restQueryKey(
      RestService.restBusinessAreasProgramsHouseholdsRetrieve,
      fullHouseholdParams,
    ),
    queryFn: () =>
      RestService.restBusinessAreasProgramsHouseholdsRetrieve(
        fullHouseholdParams,
      ),
    enabled: Boolean(household && businessArea && dynamicProgramCode),
  });

  // Fetch household members for roles logic
  const householdMembersParams = {
    businessAreaSlug: businessArea,
    id: household.id,
    programCode: dynamicProgramCode,
  };
  const { data: householdMembers, isLoading: membersLoading } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasProgramsHouseholdsMembersList,
      householdMembersParams,
    ),
    queryFn: () =>
      RestService.restBusinessAreasProgramsHouseholdsMembersList(
        householdMembersParams,
      ),
    enabled: Boolean(household && businessArea && dynamicProgramCode),
  });

  useEffect(() => {
    if (values.selectedHousehold) {
      refetchHousehold();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [values.selectedHousehold]);

  useEffect(() => {
    if (
      !values.householdDataUpdateFields ||
      values.householdDataUpdateFields.length === 0
    ) {
      setFieldValue('householdDataUpdateFields', [
        { fieldName: null, fieldValue: '' },
      ]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (householdMembers && (!values.roles || values.roles.length === 0)) {
      const membersWithRole = householdMembers.results.filter(
        (member) => member.role && member.role !== null,
      );
      // Setting a fresh [] would change values.roles and re-run this effect
      // forever when nobody in the household has a role.
      if (membersWithRole.length === 0) {
        return;
      }
      setFieldValue(
        'roles',
        membersWithRole.map((member) => ({
          individual: member.id,
          newRole: '',
        })),
      );
    }
  }, [householdMembers, setFieldValue, values.roles]);

  const householdFieldsDict = householdFieldsData;

  if (!household) {
    return (
      <div>{`You have to select a ${beneficiaryGroup?.groupLabel} earlier`}</div>
    );
  }
  if (
    fullHouseholdLoading ||
    householdFieldsLoading ||
    !fullHousehold ||
    membersLoading ||
    !householdMembers
  ) {
    return <LoadingComponent />;
  }

  const notAvailableItems = (values.householdDataUpdateFields || []).map(
    (fieldItem) => fieldItem.fieldName,
  );

  return (
    !isEditTicket && (
      <>
        <Title>
          <Typography variant="h6">{`${beneficiaryGroup?.groupLabel} Data`}</Typography>
        </Title>
        <ResponsiveGridContainer spacing={3}>
          <FieldArray
            name="householdDataUpdateFields"
            render={(arrayHelpers) => (
              <>
                {(values.householdDataUpdateFields || []).map((item, index) => (
                  <EditHouseholdDataChangeFieldRow
                    key={`${index}-${item.fieldName}`}
                    itemValue={item}
                    index={index}
                    household={fullHousehold}
                    fields={householdFieldsDict}
                    notAvailableFields={notAvailableItems}
                    onDelete={() => arrayHelpers.remove(index)}
                    values={values}
                  />
                ))}

                <ResponsiveGrid size="third">
                  <Button
                    color="primary"
                    startIcon={<AddCircleOutlined />}
                    onClick={() => {
                      arrayHelpers.push({ fieldName: null, fieldValue: null });
                    }}
                    data-cy="button-add-new-field"
                  >
                    {t('Add new field')}
                  </Button>
                </ResponsiveGrid>
              </>
            )}
          />
        </ResponsiveGridContainer>
        {/* Roles in Household Section */}
        <Title>
          <Typography variant="h6">{t('Roles in Household')}</Typography>
        </Title>
        <ResponsiveGridContainer
          spacing={2}
          sx={{
            alignItems: 'center',
          }}
        >
          <ResponsiveGrid size="third">
            <strong>{t('Full Name')}</strong>
          </ResponsiveGrid>
          <ResponsiveGrid size="third">
            <strong>{t('Current Role')}</strong>
          </ResponsiveGrid>
          <ResponsiveGrid size="quarter">
            <strong>{t('New Role')}</strong>
          </ResponsiveGrid>
          <Grid
            sx={{ display: responsiveValue('none', 'block') }}
            size={responsiveValue(12, 1)}
          />
          {/* Render all roles, including added ones */}
          {(values.roles || []).map((roleItem, index) => {
            // Find individual details from householdMembers
            const currentRoleObj = fullHousehold.rolesInHousehold.find(
              (r) => r.individual.id === roleItem.individual,
            );

            // Filter out individuals already assigned in other rows
            const usedIds = (values.roles || []).map((r, i) =>
              i !== index ? r.individual : null,
            );
            const availableChoices = householdMembers.results
              .map((ind) => ({ value: ind.id, label: ind.fullName }))
              .filter((choice) => !usedIds.includes(choice.value));
            // Only show trash can for roles added via 'Add a New Role' button (i.e., those with empty currentRoleObj)
            const isNewRole = !currentRoleObj;
            return (
              <React.Fragment key={roleItem.individual + '-' + index}>
                <ResponsiveGrid size="third">
                  <Field
                    name={`roles.${index}.individual`}
                    component={FormikSelectField}
                    label={t('Individual')}
                    choices={availableChoices}
                    fullWidth
                  />
                </ResponsiveGrid>
                <ResponsiveGrid size="third">
                  {currentRoleObj
                    ? roleDisplayMap[currentRoleObj.role ?? ''] ||
                      currentRoleObj.role
                    : 'No role'}
                </ResponsiveGrid>
                <ResponsiveGrid size="quarter">
                  <Field
                    name={`roles.${index}.newRole`}
                    component={FormikSelectField}
                    label={t('New Role')}
                    choices={roleChoices}
                    fullWidth
                  />
                </ResponsiveGrid>
                <Grid
                  sx={{ textAlign: responsiveValue('right', 'left') }}
                  size={responsiveValue(12, 1)}
                >
                  {isNewRole && (
                    <Button
                      color="secondary"
                      onClick={() => {
                        const updatedRoles = [...(values.roles || [])];
                        updatedRoles.splice(index, 1);
                        setFieldValue('roles', updatedRoles);
                      }}
                      data-cy={`button-remove-role-${index}`}
                    >
                      <DarkGrey>
                        <Delete />
                      </DarkGrey>
                    </Button>
                  )}
                </Grid>
              </React.Fragment>
            );
          })}
          {/* Add a New Role button */}
          <ResponsiveGrid size="full" sx={{ marginTop: 12 }}>
            {(() => {
              const usedIds = (values.roles || []).map((r) => r.individual);
              const availableIndividuals = householdMembers.results.filter(
                (ind) => !usedIds.includes(ind.id),
              );
              const isDisabled = availableIndividuals.length === 0;
              return (
                <Tooltip
                  title={isDisabled ? t('No more roles available') : ''}
                  placement="top"
                  arrow
                  disableHoverListener={!isDisabled}
                >
                  <span>
                    <Button
                      color="primary"
                      startIcon={<AddCircleOutlined />}
                      onClick={() => {
                        if (availableIndividuals.length > 0) {
                          const defaultIndividual = availableIndividuals[0].id;
                          setFieldValue('roles', [
                            ...(values.roles || []),
                            {
                              individual: defaultIndividual,
                              newRole: '',
                            },
                          ]);
                        }
                      }}
                      data-cy="button-add-new-role"
                      disabled={isDisabled}
                    >
                      {t('Add a New Role')}
                    </Button>
                  </span>
                </Tooltip>
              );
            })()}
          </ResponsiveGrid>
        </ResponsiveGridContainer>
      </>
    )
  );
}

export default withErrorBoundary(
  EditHouseholdDataChange,
  'EditHouseholdDataChange',
);
