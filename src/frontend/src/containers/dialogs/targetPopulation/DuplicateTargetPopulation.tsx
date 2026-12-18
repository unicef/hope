import { AutoSubmitFormOnEnter } from '@components/core/AutoSubmitFormOnEnter';
import { LoadingButton } from '@components/core/LoadingButton';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { useSnackbar } from '@hooks/useSnackBar';
import { CreatePaymentPlanModal } from '@components/paymentmodule/CreatePaymentPlanModal';
import { usePermissions } from '@hooks/usePermissions';
import { Box, Button, DialogContent, DialogTitle, Grid } from '@mui/material';
import type { ProgramDetail } from '@restgenerated/models/ProgramDetail';
import type { TargetPopulationCopy } from '@restgenerated/models/TargetPopulationCopy';
import type { TargetPopulationDetail } from '@restgenerated/models/TargetPopulationDetail';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import { PaymentPlanAutocompleteRest } from '@shared/autocompletes/rest/PaymentPlanAutocompleteRest';
import { ProgramCycleAutocompleteRest } from '@shared/autocompletes/rest/ProgramCycleAutocompleteRest';
import { FormikChipAutocomplete } from '@shared/Formik/FormikChipAutocomplete/FormikChipAutocomplete';
import { FormikTextField } from '@shared/Formik/FormikTextField';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { showApiErrorMessages } from '@utils/utils';
import { Field, Formik } from 'formik';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import * as Yup from 'yup';
import { hasPermissions, PERMISSIONS } from '../../../config/permissions';
import { Dialog } from '../Dialog';
import { DialogActions } from '../DialogActions';
import { DialogDescription } from '../DialogDescription';
import { DialogFooter } from '../DialogFooter';
import { DialogTitleWrapper } from '../DialogTitleWrapper';

const validationSchema = Yup.object().shape({
  name: Yup.string().required('Name is required'),
  programCycleId: Yup.object().shape({
    value: Yup.string().required('Programme Cycle is required'),
  }),
  paymentPlanId: Yup.object().shape({
    value: Yup.string().required('Payment Plan is required'),
  }),
});

interface DuplicateTargetPopulationProps {
  open: boolean;
  setOpen: (open: boolean) => void;
  targetPopulationId: string;
}

export const DuplicateTargetPopulation = ({
  open,
  setOpen,
  targetPopulationId,
}: DuplicateTargetPopulationProps): ReactElement => {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const { showMessage } = useSnackbar();
  const { baseUrl, businessArea, programId } = useBaseUrl();
  const queryClient = useQueryClient();
  const permissions = usePermissions();
  const [createPaymentPlanModalOpen, setCreatePaymentPlanModalOpen] =
    useState(false);

  const { data: programData } = useQuery<ProgramDetail>({
    queryKey: restQueryKey(RestService.restBusinessAreasProgramsRetrieve, {
      businessAreaSlug: businessArea,
      code: programId,
    }),
    queryFn: () =>
      RestService.restBusinessAreasProgramsRetrieve({
        businessAreaSlug: businessArea,
        code: programId,
      }),
  });
  const programPurposes = (programData?.paymentPlanPurposes ?? []).map((p) => ({
    value: p.id,
    name: p.name,
  }));

  const { mutateAsync: mutate, isPending: loading } = useMutation({
    mutationFn: ({
      businessAreaSlug,
      programCode,
      id,
      requestBody,
    }: {
      businessAreaSlug: string;
      programCode: string;
      id: string;
      requestBody: TargetPopulationCopy;
    }) =>
      RestService.restBusinessAreasProgramsTargetPopulationsCopyCreate({
        businessAreaSlug,
        programCode,
        id,
        requestBody,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: restQueryKey(
          RestService.restBusinessAreasProgramsTargetPopulationsList,
        ),
      });
    },
  });

  const initialValues = {
    name: '',
    id: targetPopulationId,
    programCycleId: {
      value: '',
      name: '',
    },
    paymentPlanId: {
      value: '',
      name: '',
    },
    paymentPlanPurposes: [] as string[],
  };

  return (
    <Dialog
      open={open}
      onClose={() => setOpen(false)}
      scroll="paper"
      aria-labelledby="form-dialog-title"
    >
      <Formik
        validationSchema={validationSchema}
        initialValues={initialValues}
        onSubmit={async (values) => {
          try {
            const programCycleId = values.programCycleId.value;
            const res = (await mutate({
              id: targetPopulationId,
              businessAreaSlug: businessArea,
              programCode: programId,
              requestBody: {
                name: values.name,
                targetPopulationId,
                programCycleId,
                paymentPlanId: values.paymentPlanId.value,
                paymentPlanPurposes: values.paymentPlanPurposes,
              },
              // The mutation's generated return type differs from the actual
              // duplicated-target-population response; cast to read `res.id`.
            })) as unknown as TargetPopulationDetail;
            setOpen(false);
            showMessage(t('Target Population Duplicated'));
            navigate(`/${baseUrl}/target-population/${res.id}`);
          } catch (e) {
            showApiErrorMessages(
              e,
              showMessage,
              t('Failed to duplicate Target Population.'),
            );
          }
        }}
      >
        {({ submitForm, setFieldValue, values, errors }) => (
          <>
            {open && <AutoSubmitFormOnEnter />}
            <DialogTitleWrapper>
              <DialogTitle>Duplicate Target Population</DialogTitle>
            </DialogTitleWrapper>
            <DialogContent>
              <DialogDescription>
                {t(
                  'Please use a unique name for the copy of this Target Population.',
                )}
                <br /> <strong>{t('Note')}</strong>:{' '}
                {t(
                  'This duplicate will copy the Target Criteria of the Programme Population and update to the latest results from the system.',
                )}
              </DialogDescription>
              <Grid container spacing={4}>
                <Grid size={{ xs: 12 }}>
                  <Field
                    name="name"
                    fullWidth
                    label={t('Name Copy of Target Population')}
                    required
                    variant="outlined"
                    component={FormikTextField}
                  />
                </Grid>
                <Grid size={{ xs: 12 }}>
                  <ProgramCycleAutocompleteRest
                    value={values.programCycleId}
                    onChange={async (e) => {
                      await setFieldValue(
                        'programCycleId',
                        e ?? { value: '', name: '' },
                      );
                      await setFieldValue('paymentPlanId', {
                        value: '',
                        name: '',
                      });
                    }}
                    required
                    error={errors.programCycleId?.value}
                  />
                </Grid>
                <Grid size={{ xs: 12 }}>
                  <Box
                    sx={{
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 2,
                    }}
                  >
                    <PaymentPlanAutocompleteRest
                      value={values.paymentPlanId}
                      onChange={async (e) => {
                        await setFieldValue('paymentPlanId', e);
                      }}
                      cycleId={values.programCycleId?.value ?? ''}
                      disabled={!values.programCycleId?.value}
                      required
                      error={errors.paymentPlanId?.value}
                    />
                    {hasPermissions(
                      PERMISSIONS.PM_PAYMENT_PLAN_CREATE,
                      permissions,
                    ) && (
                      <Button
                        variant="outlined"
                        color="primary"
                        onClick={() => setCreatePaymentPlanModalOpen(true)}
                        disabled={!values.programCycleId?.value}
                        data-cy="button-create-payment-plan"
                        sx={{ whiteSpace: 'nowrap', flexShrink: 0, mt: 1 }}
                      >
                        {t('Create Payment Plan')}
                      </Button>
                    )}
                  </Box>
                  <CreatePaymentPlanModal
                    open={createPaymentPlanModalOpen}
                    onClose={() => setCreatePaymentPlanModalOpen(false)}
                    cycleId={values.programCycleId?.value ?? ''}
                    cycleTitle={values.programCycleId?.name ?? ''}
                    onSuccess={(paymentPlan) => {
                      setFieldValue('paymentPlanId', {
                        value: paymentPlan.id,
                        name: paymentPlan.name,
                      });
                      setCreatePaymentPlanModalOpen(false);
                    }}
                  />
                </Grid>
                {programPurposes.length > 0 && (
                  <Grid size={{ xs: 12 }}>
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
            </DialogContent>
            <DialogFooter>
              <DialogActions>
                <Button data-cy="button-cancel" onClick={() => setOpen(false)}>
                  {t('CANCEL')}
                </Button>
                <LoadingButton
                  loading={loading}
                  type="submit"
                  color="primary"
                  variant="contained"
                  onClick={submitForm}
                  data-cy="button-target-population-duplicate"
                >
                  {t('Save')}
                </LoadingButton>
              </DialogActions>
            </DialogFooter>
          </>
        )}
      </Formik>
    </Dialog>
  );
};
