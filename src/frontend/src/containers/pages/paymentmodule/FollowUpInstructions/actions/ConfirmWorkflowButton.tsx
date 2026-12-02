import { DialogFooter } from '@containers/dialogs/DialogFooter';
import { DialogTitleWrapper } from '@containers/dialogs/DialogTitleWrapper';
import { LoadingButton } from '@core/LoadingButton';
import { useSnackbar } from '@hooks/useSnackBar';
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  TextField,
} from '@mui/material';
import type { FollowUpInstructionDetail } from '@restgenerated/models/FollowUpInstructionDetail';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import { showApiErrorMessages } from '@utils/utils';
import type { ReactElement } from 'react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { COMMENT_MAX_LENGTH } from 'src/config';
import {
  ExchangeRateLookupFailureDialog,
  ExchangeRateUpdateDialog,
  type AuthorizationRateUpdate,
} from '../../ExchangeRateUpdateDialog';

interface ConfirmWorkflowButtonProps {
  label: string;
  instruction: FollowUpInstructionDetail;
  mutationFn: (comment?: string) => Promise<unknown>;
  successMessage: string;
  withComment?: boolean;
  confirmMessage?: string;
  color?: 'primary' | 'secondary' | 'error' | 'inherit';
  variant?: 'contained' | 'outlined' | 'text';
  dataCy?: string;
  showRateUpdate?: boolean;
}

export function ConfirmWorkflowButton({
  label,
  instruction,
  mutationFn,
  successMessage,
  withComment = false,
  confirmMessage,
  color = 'primary',
  variant = 'contained',
  dataCy,
  showRateUpdate = false,
}: ConfirmWorkflowButtonProps): ReactElement {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [comment, setComment] = useState('');
  const [rateUpdate, setRateUpdate] = useState<AuthorizationRateUpdate | null>(
    null,
  );
  const [rateLookupFailed, setRateLookupFailed] = useState(false);
  const { showMessage } = useSnackbar();
  const queryClient = useQueryClient();

  const invalidateInstructionQueries = async (): Promise<void> => {
    await queryClient.invalidateQueries({
      queryKey: restQueryKey(
        RestService.restBusinessAreasProgramsFollowUpInstructionsRetrieve,
      ),
    });
    await queryClient.invalidateQueries({
      queryKey: restQueryKey(
        RestService.restBusinessAreasProgramsFollowUpInstructionsList,
      ),
    });
  };

  const { mutate, isPending } = useMutation({
    mutationFn: () => mutationFn(comment || undefined),
    onSuccess: async (response) => {
      setOpen(false);
      setComment('');
      showMessage(t(successMessage));
      const result = response as FollowUpInstructionDetail & {
        authorizationRateUpdate?: AuthorizationRateUpdate;
        authorizationRateLookupFailed?: boolean;
      };
      if (showRateUpdate && result.authorizationRateUpdate) {
        setRateUpdate(result.authorizationRateUpdate);
        return;
      }
      if (showRateUpdate && result.authorizationRateLookupFailed) {
        setRateLookupFailed(true);
        return;
      }
      await invalidateInstructionQueries();
    },
    onError: (e) => {
      showApiErrorMessages(e, showMessage);
    },
  });

  const handleClose = (): void => {
    setOpen(false);
    setComment('');
  };

  return (
    <>
      <Button
        variant={variant}
        color={color}
        onClick={() => setOpen(true)}
        data-cy={dataCy}
      >
        {t(label)}
      </Button>
      <Dialog open={open} onClose={handleClose} maxWidth="sm" fullWidth>
        <DialogTitleWrapper>
          <DialogTitle>{t(label)}</DialogTitle>
        </DialogTitleWrapper>
        <DialogContent>
          {confirmMessage && <p>{t(confirmMessage)}</p>}
          {withComment && (
            <TextField
              name="comment"
              label={t('Comment')}
              multiline
              rows={3}
              fullWidth
              value={comment}
              onChange={(e) => setComment(e.target.value)}
              variant="outlined"
              slotProps={{ htmlInput: { maxLength: COMMENT_MAX_LENGTH } }}
            />
          )}
        </DialogContent>
        <DialogFooter>
          <DialogActions>
            <Button onClick={handleClose}>{t('CANCEL')}</Button>
            <LoadingButton
              loading={isPending}
              color={color}
              variant="contained"
              onClick={() => mutate()}
              data-cy={`${dataCy}-confirm`}
            >
              {t('Confirm')}
            </LoadingButton>
          </DialogActions>
        </DialogFooter>
      </Dialog>
      <ExchangeRateUpdateDialog
        rateUpdate={rateUpdate}
        currencyVisionCode={instruction.currencyVisionCode}
        onClose={() => {
          setRateUpdate(null);
          void invalidateInstructionQueries();
        }}
      />
      <ExchangeRateLookupFailureDialog
        open={rateLookupFailed}
        onClose={() => {
          setRateLookupFailed(false);
          void invalidateInstructionQueries();
        }}
      />
    </>
  );
}
