import { DialogContainer } from '@containers/dialogs/DialogContainer';
import { DialogFooter } from '@containers/dialogs/DialogFooter';
import { DialogTitleWrapper } from '@containers/dialogs/DialogTitleWrapper';
import { ErrorButton } from '@core/ErrorButton';
import { GreyText } from '@core/GreyText';
import { LoadingButton } from '@core/LoadingButton';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { useSnackbar } from '@hooks/useSnackBar';
import CloseIcon from '@mui/icons-material/Close';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  Typography,
} from '@mui/material';
import type { ApprovalProcess } from '@restgenerated/models/ApprovalProcess';
import { RestService } from '@restgenerated/services/RestService';
import { FormikTextField } from '@shared/Formik/FormikTextField/FormikTextField';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { restQueryKey } from '@utils/queryKeys';
import { showApiErrorMessages } from '@utils/utils';
import { Field, Form, Formik } from 'formik';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import * as Yup from 'yup';
import { useProgramContext } from '../../../../../programContext';
import { COMMENT_MAX_LENGTH } from 'src/config';
import type { PaymentPlanDetail } from '../types';

export type PaymentPlanAcceptanceAction =
  'approve' | 'authorize' | 'markAsReleased' | 'reject';

interface ActionConfig {
  request: typeof RestService.restBusinessAreasProgramsPaymentPlansApproveCreate;
  label: string;
  title: string;
  question: string;
  successMessage: string;
  dataCy: string;
  // Shown when this action completes the stage.
  lastActionNote: string;
  isLastAction: (process: ApprovalProcess | undefined) => boolean;
}

const isLast = (
  done: unknown[] | undefined,
  required: number | undefined,
): boolean => (required ?? 0) - 1 === (done?.length ?? 0);

const ACTIONS: Record<PaymentPlanAcceptanceAction, ActionConfig> = {
  approve: {
    request: (args) =>
      RestService.restBusinessAreasProgramsPaymentPlansApproveCreate(args),
    label: 'Approve',
    title: 'Approve Payment Plan',
    question: 'Are you sure you want to approve this Payment Plan?',
    successMessage: 'Payment Plan has been approved.',
    dataCy: 'button-approve',
    lastActionNote:
      'Note: You are the last approver. Upon proceeding, this Payment Plan will be automatically moved to authorization stage.',
    isLastAction: (process) =>
      isLast(process?.actions?.approval, process?.approvalNumberRequired),
  },
  authorize: {
    request: (args) =>
      RestService.restBusinessAreasProgramsPaymentPlansAuthorizeCreate(args),
    label: 'Authorize',
    title: 'Authorize Payment Plan',
    question: 'Are you sure you want to authorize this Payment Plan?',
    successMessage: 'Payment Plan has been authorized.',
    dataCy: 'button-authorize',
    lastActionNote:
      'Note: Upon Proceeding, this Payment Plan will be automatically moved to Finance Release stage.',
    isLastAction: (process) =>
      isLast(
        process?.actions?.authorization,
        process?.authorizationNumberRequired,
      ),
  },
  markAsReleased: {
    request: (args) =>
      RestService.restBusinessAreasProgramsPaymentPlansMarkAsReleasedCreate(
        args,
      ),
    label: 'Mark as released',
    title: 'Mark as Released',
    question: 'Are you sure you want to mark this Payment Plan as released?',
    successMessage: 'Payment Plan has been marked as released.',
    dataCy: 'button-mark-as-released',
    lastActionNote:
      'Note: You are the last reviewer. Upon proceeding, this Payment Plan will be automatically moved to accepted status',
    isLastAction: (process) =>
      isLast(
        process?.actions?.financeRelease,
        process?.financeReleaseNumberRequired,
      ),
  },
  reject: {
    request: (args) =>
      RestService.restBusinessAreasProgramsPaymentPlansRejectCreate(args),
    label: 'Reject',
    title: 'Reject Payment Plan',
    question: 'Are you sure you want to reject this Payment Plan?',
    successMessage: 'Payment Plan has been rejected.',
    dataCy: 'button-reject',
    lastActionNote:
      'Note: Upon proceeding this Payment Plan will be automatically moved to locked status.',
    isLastAction: () => true,
  },
};

interface AcceptanceActionPaymentPlanButtonProps {
  paymentPlan: PaymentPlanDetail;
  action: PaymentPlanAcceptanceAction;
}

interface AuthorizationRateUpdate {
  originalRate: string;
  latestRate: string;
  lastChangedOn: string | null;
  originalTotalUsd: string;
  latestTotalUsd: string;
  differenceUsd: string;
}

const formatUsd = (amount: string): string =>
  `USD ${Number(amount).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;

const formatRate = (rate: string): string =>
  rate.includes('.') ? rate.replace(/0+$/, '').replace(/\.$/, '') : rate;

export function AcceptanceActionPaymentPlanButton({
  paymentPlan,
  action,
}: AcceptanceActionPaymentPlanButtonProps): ReactElement {
  const { t } = useTranslation();
  const { isActiveProgram } = useProgramContext();
  const { businessArea, programId } = useBaseUrl();
  const { showMessage } = useSnackbar();
  const queryClient = useQueryClient();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [rateUpdate, setRateUpdate] = useState<AuthorizationRateUpdate | null>(
    null,
  );
  const config = ACTIONS[action];

  const invalidatePaymentPlanQueries = async (): Promise<void> => {
    await Promise.all(
      [
        RestService.restBusinessAreasProgramsPaymentPlansRetrieve,
        RestService.restBusinessAreasProgramsPaymentPlansList,
        RestService.restBusinessAreasProgramsPaymentListsList,
      ].map((fn) =>
        queryClient.invalidateQueries({ queryKey: restQueryKey(fn) }),
      ),
    );
  };

  const closeRateUpdate = (): void => {
    // TODO(business): Confirm whether the changed total must be acknowledged before authorization.
    setRateUpdate(null);
    void invalidatePaymentPlanQueries();
  };

  const { mutate, isPending } = useMutation({
    mutationFn: (comment: string) =>
      config.request({
        businessAreaSlug: businessArea,
        programCode: programId,
        id: paymentPlan.id,
        requestBody: { comment },
      }),
    onSuccess: async (response) => {
      showMessage(t(config.successMessage));
      setDialogOpen(false);
      if (action === 'authorize') {
        const result = response as PaymentPlanDetail & {
          authorizationRateUpdate?: AuthorizationRateUpdate;
        };
        if (result.authorizationRateUpdate) {
          setRateUpdate(result.authorizationRateUpdate);
          return;
        }
      }
      await invalidatePaymentPlanQueries();
    },
    onError: (error) => showApiErrorMessages(error, showMessage),
  });

  const validationSchema = Yup.object().shape({
    comment: Yup.string()
      .min(4, 'Too short')
      .max(COMMENT_MAX_LENGTH, 'Too long'),
  });
  const showLastActionNote = config.isLastAction(
    paymentPlan.approvalProcess?.[0],
  );

  return (
    <Formik
      initialValues={{ comment: '' }}
      onSubmit={(values, { resetForm }) => {
        mutate(values.comment, { onSuccess: () => resetForm() });
      }}
      validationSchema={validationSchema}
    >
      {({ submitForm, resetForm }) => (
        <>
          <Box sx={{ p: 2 }}>
            {action === 'reject' ? (
              <ErrorButton
                onClick={() => setDialogOpen(true)}
                data-cy={config.dataCy}
                disabled={!isActiveProgram}
              >
                {t(config.label)}
              </ErrorButton>
            ) : (
              <Button
                color="primary"
                variant="contained"
                onClick={() => setDialogOpen(true)}
                data-cy={config.dataCy}
                disabled={!isActiveProgram}
              >
                {t(config.label)}
              </Button>
            )}
          </Box>
          <Dialog
            open={dialogOpen}
            onClose={() => {
              resetForm();
              setDialogOpen(false);
            }}
            scroll="paper"
            aria-labelledby="form-dialog-title"
            maxWidth="md"
          >
            <DialogTitleWrapper>
              <DialogTitle>{t(config.title)}</DialogTitle>
            </DialogTitleWrapper>
            <DialogContent>
              <DialogContainer>
                <Box sx={{ p: 5 }}>{t(config.question)}</Box>
                {showLastActionNote && (
                  <Box sx={{ p: 5 }}>
                    <GreyText>{t(config.lastActionNote)}</GreyText>
                  </Box>
                )}
                <Form>
                  <Field
                    name="comment"
                    multiline
                    minRows={3}
                    fullWidth
                    variant="filled"
                    label="Comment (optional)"
                    component={FormikTextField}
                  />
                </Form>
              </DialogContainer>
            </DialogContent>
            <DialogFooter>
              <DialogActions>
                <Button
                  onClick={() => {
                    resetForm();
                    setDialogOpen(false);
                  }}
                >
                  CANCEL
                </Button>
                <LoadingButton
                  loading={isPending}
                  type="submit"
                  color="primary"
                  variant="contained"
                  onClick={submitForm}
                  data-cy="button-submit"
                >
                  {t(config.label)}
                </LoadingButton>
              </DialogActions>
            </DialogFooter>
          </Dialog>
          <Dialog
            open={rateUpdate !== null}
            onClose={closeRateUpdate}
            aria-labelledby="exchange-rate-update-title"
            maxWidth="md"
            fullWidth
          >
            <DialogTitle
              sx={{ display: 'flex', justifyContent: 'space-between' }}
            >
              <span id="exchange-rate-update-title">
                {t('Exchange Rate Updated')}
              </span>
              <IconButton aria-label={t('Close')} onClick={closeRateUpdate}>
                <CloseIcon />
              </IconButton>
            </DialogTitle>
            {rateUpdate && (
              <DialogContent>
                <Box
                  sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 3 }}
                >
                  <InfoOutlinedIcon color="primary" fontSize="large" />
                  <Typography fontWeight={600}>
                    {t(
                      'The UN exchange rate changed since the entitlement was applied. The latest rate has been applied automatically.',
                    )}
                  </Typography>
                </Box>
                <Box
                  sx={{
                    display: 'grid',
                    gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
                    gap: 2,
                  }}
                >
                  <Box sx={{ p: 2, bgcolor: '#eaf2ff', textAlign: 'center' }}>
                    <Typography fontWeight={600}>
                      {t('Original Rate')}
                    </Typography>
                    <Typography variant="h6">
                      {`1 USD = ${formatRate(rateUpdate.originalRate)} ${paymentPlan.currencyVisionCode}`}
                    </Typography>
                    <Typography>
                      {t('Rate last changed on')}:{' '}
                      {rateUpdate.lastChangedOn ?? t('Date unavailable')}
                    </Typography>
                    <Typography>
                      {t('Total')}: {formatUsd(rateUpdate.originalTotalUsd)}
                    </Typography>
                  </Box>
                  <Box sx={{ p: 2, bgcolor: '#fff1e5', textAlign: 'center' }}>
                    <Typography fontWeight={600}>
                      {t('Latest UN Rate')}
                    </Typography>
                    <Typography variant="h6">
                      {`1 USD = ${formatRate(rateUpdate.latestRate)} ${paymentPlan.currencyVisionCode}`}
                    </Typography>
                    <Typography>{t('Latest available rate')}</Typography>
                    <Typography>
                      {t('Total')}: {formatUsd(rateUpdate.latestTotalUsd)}
                    </Typography>
                  </Box>
                </Box>
                <Box
                  sx={{ p: 2, mt: 2, bgcolor: 'grey.100', textAlign: 'center' }}
                >
                  <Typography fontWeight={600}>
                    {t('Difference in total USD amount')}:{' '}
                    <Box
                      component="span"
                      sx={{
                        color:
                          Number(rateUpdate.differenceUsd) < 0
                            ? 'error.main'
                            : 'success.main',
                      }}
                    >
                      {Number(rateUpdate.differenceUsd) < 0 ? '-' : '+'}
                      {formatUsd(
                        String(Math.abs(Number(rateUpdate.differenceUsd))),
                      )}
                    </Box>
                  </Typography>
                </Box>
              </DialogContent>
            )}
          </Dialog>
        </>
      )}
    </Formik>
  );
}
