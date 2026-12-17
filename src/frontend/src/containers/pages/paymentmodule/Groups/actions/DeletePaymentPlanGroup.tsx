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
import type { PaymentPlanGroupDetail } from '../types';
import { showApiErrorMessages } from '@utils/utils';
import { HeaderIconAction } from '@core/HeaderIconAction';

interface DeletePaymentPlanGroupProps {
  group: PaymentPlanGroupDetail | null;
}

export function DeletePaymentPlanGroup({
  group,
}: DeletePaymentPlanGroupProps): ReactElement | null {
  const { t } = useTranslation();
  const { businessArea, baseUrl, programId } = useBaseUrl();
  const { showMessage } = useSnackbar();
  const navigate = useNavigate();
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const permissions = usePermissions();
  const { mutateAsync: deleteGroup, isPending: loadingDelete } = useMutation({
    mutationFn: async () =>
      RestService.restBusinessAreasProgramsPaymentPlanGroupsDestroy({
        businessAreaSlug: businessArea,
        programCode: programId,
        id: group?.id ?? '',
      }),
  });

  if (!hasPermissions(PERMISSIONS.PM_PAYMENT_PLAN_GROUP_DELETE, permissions))
    return null;
  // Only show delete button when group has no payment plans
  if (!group || group.paymentPlansCount > 0) return null;

  const handleDelete = async (): Promise<void> => {
    try {
      await deleteGroup();
      showMessage(t('Group Deleted'));
      navigate(`/${baseUrl}/payment-module/groups`);
    } catch (e) {
      showApiErrorMessages(e, showMessage);
    }
  };

  return (
    <>
      <HeaderIconAction
        icon={<Delete />}
        label={t('Delete group')}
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
            aria-label={t('Delete group')}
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
          <DialogTitle>{t('Delete Group')}</DialogTitle>
        </DialogTitleWrapper>
        <DialogContent>
          <DialogContainer>
            <Box
              data-cy="delete-group-message"
              sx={{
                p: 5,
              }}
            >
              {t('Are you sure you want to remove this Group?')}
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
