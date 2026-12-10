import { AutoSubmitFormOnEnter } from '@components/core/AutoSubmitFormOnEnter';
import { PermissionDenied } from '@components/core/PermissionDenied';
import withErrorBoundary from '@components/core/withErrorBoundary';
import { CreatePaymentPlanGroupModal } from '@components/paymentmodule/CreatePaymentPlanGroupModal';
import CreateTargetPopulationHeader from '@components/targeting/CreateTargetPopulation/CreateTargetPopulationHeader';
import Exclusions from '@components/targeting/CreateTargetPopulation/Exclusions';
import { PaperContainer } from '@components/targeting/PaperContainer';
import AddFilterTargetingCriteriaDisplay from '@components/targeting/TargetingCriteriaDisplay/AddFilterTargetingCriteriaDisplay';
import { useEnteredIdsConfirmation } from '@components/targeting/useEnteredIdsConfirmation';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { usePermissions } from '@hooks/usePermissions';
import { useSnackbar } from '@hooks/useSnackBar';
import { Box, Button, Divider, Grid, Typography } from '@mui/material';
import type { BusinessArea } from '@restgenerated/models/BusinessArea';
import { RestService } from '@restgenerated/services/RestService';
import { FormikTextField } from '@shared/Formik/FormikTextField';
import { FormikChipAutocomplete } from '@shared/Formik/FormikChipAutocomplete/FormikChipAutocomplete';
import { PaymentPlanGroupAutocompleteRest } from '@shared/autocompletes/rest/PaymentPlanGroupAutocompleteRest';
import { ProgramCycleAutocompleteRest } from '@shared/autocompletes/rest/ProgramCycleAutocompleteRest';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { restQueryKey } from '@utils/queryKeys';
import {
  getTargetingCriteriaVariables,
  HhIndIdValidation,
} from '@utils/targetingUtils';
import { showApiErrorMessages } from '@utils/utils';
import { Field, FieldArray, Form, Formik } from 'formik';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { useProgramContext } from 'src/programContext';
import { responsiveGridSize } from 'src/responsive';
import * as Yup from 'yup';
import { hasPermissions, PERMISSIONS } from '../../../config/permissions';
import type { ProgramDetail } from '@restgenerated/models/ProgramDetail';

const CreateTargetPopulationPage = (): ReactElement => {
  const { t } = useTranslation();
  const { programCode, businessAreaSlug, baseUrl } = useBaseUrl();
  const { isSocialDctType, isStandardDctType } = useProgramContext();
  const initialValues = {
    name: '',
    criterias: [],
    program: programCode,
    programCycleId: {
      value: '',
      name: '',
    },
    paymentPlanGroupId: {
      value: '',
      name: '',
    },
    excludedIds: '',
    exclusionReason: '',
    flagExcludeIfActiveAdjudicationTicket: false,
    flagExcludeIfOnSanctionList: false,
    householdIds: '',
    individualIds: '',
    alternativeCollectorsIds: '',
    deliveryMechanism: '',
    fsp: '',
    paymentPlanPurposes: [] as string[],
  };
  const queryClient = useQueryClient();
  const { mutateAsync: createTargetPopulation, isPending: loadingCreate } =
    useMutation({
      mutationFn: ({ requestBody }: { requestBody: any }) =>
        RestService.restBusinessAreasProgramsTargetPopulationsCreate({
          businessAreaSlug,
          programCode,
          requestBody,
        }),
      onSuccess: () => {
        queryClient.invalidateQueries({
          queryKey: restQueryKey(
            RestService.restBusinessAreasProgramsTargetPopulationsList,
          ),
        });
        queryClient.invalidateQueries({
          queryKey: restQueryKey(RestService.restBusinessAreasProgramsRetrieve),
        });
      },
    });
  const { showMessage } = useSnackbar();
  const confirmEnteredIds = useEnteredIdsConfirmation();
  const permissions = usePermissions();
  const navigate = useNavigate();

  const { data: businessAreaData } = useQuery<BusinessArea>({
    queryKey: restQueryKey(RestService.restBusinessAreasRetrieve, {
      slug: businessAreaSlug,
    }),
    queryFn: () =>
      RestService.restBusinessAreasRetrieve({
        slug: businessAreaSlug,
      }),
  });
  const { data: program } = useQuery<ProgramDetail>({
    queryKey: restQueryKey(RestService.restBusinessAreasProgramsRetrieve, {
      businessAreaSlug,
      code: programCode,
    }),
    queryFn: () =>
      RestService.restBusinessAreasProgramsRetrieve({
        businessAreaSlug,
        code: programCode,
      }),
  });

  const [createGroupModalOpen, setCreateGroupModalOpen] = useState(false);

  if (permissions === null) return null;
  if (!businessAreaData) return null;
  if (!program) return null;
  if (!hasPermissions(PERMISSIONS.TARGETING_CREATE, permissions))
    return <PermissionDenied permission={PERMISSIONS.TARGETING_CREATE} />;
  if (!hasPermissions(PERMISSIONS.PM_PROGRAMME_CYCLE_VIEW_LIST, permissions))
    return (
      <PermissionDenied permission={PERMISSIONS.PM_PROGRAMME_CYCLE_VIEW_LIST} />
    );

  const screenBeneficiary = program?.screenBeneficiary;
  const programPurposes = (program?.paymentPlanPurposes ?? []).map((p) => ({
    value: p.id,
    name: p.name,
  }));
  const validationSchema = Yup.object().shape({
    name: Yup.string()
      .required(t('Targeting Name is required'))
      .min(3, t('Targeting Name should have at least 3 characters.'))
      .max(255, t('Targeting Name should have at most 255 characters.')),
    excludedIds: HhIndIdValidation,
    exclusionReason: Yup.string().max(500, t('Too long')),
    programCycleId: Yup.object().shape({
      value: Yup.string().required('Programme Cycle is required'),
    }),
    paymentPlanGroupId: Yup.object().shape({
      value: Yup.string().required('Payment Plan Group is required'),
    }),
  });

  const handleSubmit = async (values: any): Promise<void> => {
    const fsp = values.criterias[0]?.fsp || null;
    const deliveryMechanism = values.criterias[0]?.deliveryMechanism || null;
    const requestBody = {
      programCycleId: values.programCycleId.value,
      paymentPlanGroupId: values.paymentPlanGroupId.value,
      name: values.name,
      excludedIds: values.excludedIds,
      exclusionReason: values.exclusionReason,
      fspId: fsp,
      deliveryMechanismCode: deliveryMechanism,
      flagExcludeIfActiveAdjudicationTicket:
        values.flagExcludeIfActiveAdjudicationTicket,
      flagExcludeIfOnSanctionList: values.flagExcludeIfOnSanctionList,
      paymentPlanPurposes: values.paymentPlanPurposes,
      ...getTargetingCriteriaVariables(values),
    };

    try {
      if (!(await confirmEnteredIds(values.criterias, values.excludedIds))) {
        return;
      }
      const res = await createTargetPopulation({
        requestBody,
      });
      showMessage(t('Target Population Created'));
      navigate(`/${baseUrl}/target-population/${res.id}`);
    } catch (e) {
      showApiErrorMessages(e, showMessage);
    }
  };

  return (
    <Formik
      initialValues={initialValues}
      validationSchema={validationSchema}
      onSubmit={handleSubmit}
    >
      {({ submitForm, values, setFieldValue, errors, isSubmitting }) => {
        return (
          <Form>
            <AutoSubmitFormOnEnter />
            <CreateTargetPopulationHeader
              handleSubmit={submitForm}
              loading={loadingCreate || isSubmitting}
              values={values}
              baseUrl={baseUrl}
              permissions={permissions}
            />
            <PaperContainer>
              <Box
                sx={{
                  pt: 3,
                  pb: 3,
                }}
              >
                <Typography variant="h6">{t('Targeting Criteria')}</Typography>
              </Box>
              <Grid
                container
                spacing={3}
                sx={{
                  mb: 5,
                }}
              >
                <Grid size={responsiveGridSize('half')}>
                  <ProgramCycleAutocompleteRest
                    value={values.programCycleId}
                    onChange={async (e) => {
                      await setFieldValue(
                        'programCycleId',
                        e ?? { value: '', name: '' },
                      );
                      await setFieldValue('paymentPlanGroupId', {
                        value: '',
                        name: '',
                      });
                    }}
                    required
                    // @ts-ignore
                    error={errors.programCycleId?.value}
                  />
                </Grid>
                <Grid size={responsiveGridSize('half')}>
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 2,
                    }}
                  >
                    <PaymentPlanGroupAutocompleteRest
                      value={values.paymentPlanGroupId}
                      onChange={async (e) => {
                        await setFieldValue('paymentPlanGroupId', e);
                      }}
                      cycleId={values.programCycleId?.value ?? ''}
                      disabled={!values.programCycleId?.value}
                      required
                      // @ts-ignore
                      error={errors.paymentPlanGroupId?.value}
                    />
                    {hasPermissions(
                      PERMISSIONS.PM_PAYMENT_PLAN_GROUP_CREATE,
                      permissions,
                    ) && (
                      <Button
                        variant="outlined"
                        color="primary"
                        onClick={() => setCreateGroupModalOpen(true)}
                        disabled={!values.programCycleId?.value}
                        data-cy="button-create-group"
                        sx={{ whiteSpace: 'nowrap', flexShrink: 0, mt: 1 }}
                      >
                        {t('Create Group')}
                      </Button>
                    )}
                  </Box>
                </Grid>
              </Grid>
              <CreatePaymentPlanGroupModal
                open={createGroupModalOpen}
                onClose={() => setCreateGroupModalOpen(false)}
                cycleId={values.programCycleId?.value ?? ''}
                cycleTitle={values.programCycleId?.name ?? ''}
                onSuccess={(group) => {
                  setFieldValue('paymentPlanGroupId', {
                    value: group.id,
                    name: group.name,
                  });
                  setCreateGroupModalOpen(false);
                }}
              />
              <Grid container spacing={3}>
                <Grid size={responsiveGridSize('half')}>
                  <Field
                    name="name"
                    label={t('Target Population Name')}
                    type="text"
                    fullWidth
                    required
                    component={FormikTextField}
                    variant="outlined"
                    data-cy="input-name"
                  />
                </Grid>
                {programPurposes.length > 0 && (
                  <Grid size={responsiveGridSize('half')}>
                    <Field
                      name="paymentPlanPurposes"
                      label={t('Payment Plan Purposes')}
                      required
                      choices={programPurposes}
                      component={FormikChipAutocomplete}
                      data-cy="input-payment-plan-purposes"
                    />
                  </Grid>
                )}
              </Grid>
              <Box
                sx={{
                  pt: 6,
                  pb: 6,
                }}
              >
                <Divider />
              </Box>
              {values.program ? (
                <FieldArray
                  name="criterias"
                  render={(arrayHelpers) => (
                    <AddFilterTargetingCriteriaDisplay
                      helpers={arrayHelpers}
                      rules={values.criterias}
                      screenBeneficiary={screenBeneficiary}
                      isStandardDctType={isStandardDctType}
                      isSocialDctType={isSocialDctType}
                      isEdit
                    />
                  )}
                />
              ) : null}
            </PaperContainer>
            <Exclusions />
            <Box
              sx={{
                pt: 3,
                pb: 3,
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
              }}
            >
              <Typography style={{ color: '#b1b1b5' }} variant="h6">
                {t('Save to see the list of households')}
              </Typography>
              <Typography style={{ color: '#b1b1b5' }} variant="subtitle1">
                {t('List of households will be available after saving')}
              </Typography>
            </Box>
          </Form>
        );
      }}
    </Formik>
  );
};

export default withErrorBoundary(
  CreateTargetPopulationPage,
  'CreateTargetPopulationPage',
);
