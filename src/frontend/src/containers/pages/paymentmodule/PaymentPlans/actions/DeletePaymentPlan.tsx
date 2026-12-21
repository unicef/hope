import { DialogContainer } from '@containers/dialogs/DialogContainer';
import { DialogFooter } from '@containers/dialogs/DialogFooter';
import { DialogTitleWrapper } from '@containers/dialogs/DialogTitleWrapper';
import { LoadingButton } from '@core/LoadingButton';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { usePermissions } from '@hooks/usePermissions';
import { hasPermissions, PERMISSIONS } from '../../../../../config/permissions';
import { useSnackbar } from '@hooks/useSnackBar';
import { Delete } from '@mui/icons-material';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
} from '@mui/material';
import { RestService } from '@restgenerated/services/RestService';
import { useMutation } from '@tanstack/react-query';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import type { PaymentPlanDetail } from '../types';
import { showApiErrorMessages } from '@utils/utils';
import { HeaderIconAction } from '@core/HeaderIconAction';

interface DeletePaymentPlanProps {
  paymentPlan: PaymentPlanDetail | null;
}

export function DeletePaymentPlan({
  paymentPlan,
}: DeletePaymentPlanProps): ReactElement | null {
  const { t } = useTranslation();
  const { businessArea, baseUrl, programId } = useBaseUrl();
  const { showMessage } = useSnackbar();
  const navigate = useNavigate();
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const permissions = usePermissions();
  const { mutateAsync: deletePaymentPlan, isPending: loadingDelete } =
    useMutation({
      mutationFn: async () =>
        RestService.restBusinessAreasProgramsPaymentPlansDestroy({
          businessAreaSlug: businessArea,
          programCode: programId,
          id: paymentPlan?.id ?? '',
        }),
    });

  if (!hasPermissions(PERMISSIONS.PM_PAYMENT_PLAN_DELETE, permissions))
    return null;
  // Only show delete button when payment plan has no payment lists
  if (!paymentPlan || paymentPlan.paymentListsCount > 0) return null;

  const handleDelete = async (): Promise<void> => {
    try {
      await deletePaymentPlan();
      showMessage(t('Payment Plan Deleted'));
      navigate(`/${baseUrl}/payment-module/payment-plans`);
    } catch (e) {
      showApiErrorMessages(e, showMessage);
    }
  };

  return (
    <>
      <HeaderIconAction
        icon={<Delete />}
        label={t('Delete payment plan')}
        onClick={() => setDeleteDialogOpen(true)}
        dataCy="button-delete-group"
      >
        <Box
          sx={{
            p: 2,
          }}
        >
          <IconButton
            onClick={() => setDeleteDialogOpen(true)}
            aria-label={t('Delete payment plan')}
            data-cy="button-delete-group"
          >
            <Delete />
          </IconButton>
        </Box>
      </HeaderIconAction>
      <Dialog
        open={deleteDialogOpen}
        onClose={() => setDeleteDialogOpen(false)}
        scroll="paper"
        aria-labelledby="form-dialog-title"
        maxWidth="md"
      >
        <DialogTitleWrapper>
          <DialogTitle>{t('Delete Payment Plan')}</DialogTitle>
        </DialogTitleWrapper>
        <DialogContent>
          <DialogContainer>
            <Box
              data-cy="delete-group-message"
              sx={{
                p: 5,
              }}
            >
              {t('Are you sure you want to remove this Payment Plan?')}
            </Box>
          </DialogContainer>
        </DialogContent>
        <DialogFooter>
          <DialogActions>
            <Button onClick={() => setDeleteDialogOpen(false)}>
              {t('CANCEL')}
            </Button>
            <LoadingButton
              loading={loadingDelete}
              type="submit"
              color="primary"
              variant="contained"
              onClick={() => handleDelete()}
              data-cy="button-submit"
            >
              {t('Delete')}
            </LoadingButton>
          </DialogActions>
        </DialogFooter>
      </Dialog>
    </>
  );
}
