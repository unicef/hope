import CloseIcon from '@mui/icons-material/Close';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import {
  Box,
  Dialog,
  DialogContent,
  DialogTitle,
  IconButton,
  Typography,
} from '@mui/material';
import type { ReactElement } from 'react';
import { useTranslation } from 'react-i18next';

export interface AuthorizationRateUpdate {
  originalRate: string | null;
  latestRate: string;
  lastChangedOn: string | null;
  originalTotalUsd: string;
  latestTotalUsd: string;
  differenceUsd: string;
}

interface ExchangeRateUpdateDialogProps {
  rateUpdate: AuthorizationRateUpdate | null;
  currencyVisionCode: string | null;
  onClose: () => void;
}

const formatUsd = (amount: string): string =>
  `USD ${Number(amount).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;

const formatRate = (rate: string): string =>
  rate.includes('.') ? rate.replace(/0+$/, '').replace(/\.$/, '') : rate;

export function ExchangeRateUpdateDialog({
  rateUpdate,
  currencyVisionCode,
  onClose,
}: ExchangeRateUpdateDialogProps): ReactElement {
  const { t } = useTranslation();

  return (
    <Dialog
      open={rateUpdate !== null}
      onClose={onClose}
      aria-labelledby="exchange-rate-update-title"
      maxWidth="md"
      fullWidth
    >
      <DialogTitle
        id="exchange-rate-update-title"
        sx={{ display: 'flex', justifyContent: 'space-between' }}
      >
        {t('Exchange Rate Updated')}
        <IconButton aria-label={t('Close')} onClick={onClose}>
          <CloseIcon />
        </IconButton>
      </DialogTitle>
      {rateUpdate && (
        <DialogContent>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 3 }}>
            <InfoOutlinedIcon color="primary" fontSize="large" />
            <Typography sx={{ fontWeight: 600 }}>
              {rateUpdate.originalRate === null
                ? t(
                    'No exchange rate was recorded before authorization. The latest UN rate has been applied automatically.',
                  )
                : t(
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
              <Typography sx={{ fontWeight: 600 }}>
                {t('Original Rate')}
              </Typography>
              {rateUpdate.originalRate === null ? (
                <Typography variant="h6">
                  {t('No previous rate recorded')}
                </Typography>
              ) : (
                <>
                  <Typography variant="h6">
                    {`1 USD = ${formatRate(rateUpdate.originalRate)} ${currencyVisionCode ?? ''}`}
                  </Typography>
                  <Typography>
                    {t('Rate last changed on')}:{' '}
                    {rateUpdate.lastChangedOn ?? t('Date unavailable')}
                  </Typography>
                </>
              )}
              <Typography>
                {t('Total')}: {formatUsd(rateUpdate.originalTotalUsd)}
              </Typography>
            </Box>
            <Box sx={{ p: 2, bgcolor: '#fff1e5', textAlign: 'center' }}>
              <Typography sx={{ fontWeight: 600 }}>
                {t('Latest UN Rate')}
              </Typography>
              <Typography variant="h6">
                {`1 USD = ${formatRate(rateUpdate.latestRate)} ${currencyVisionCode ?? ''}`}
              </Typography>
              <Typography>{t('Latest available rate')}</Typography>
              <Typography>
                {t('Total')}: {formatUsd(rateUpdate.latestTotalUsd)}
              </Typography>
            </Box>
          </Box>
          <Box sx={{ p: 2, mt: 2, bgcolor: 'grey.100', textAlign: 'center' }}>
            <Typography sx={{ fontWeight: 600 }}>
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
                {formatUsd(String(Math.abs(Number(rateUpdate.differenceUsd))))}
              </Box>
            </Typography>
          </Box>
        </DialogContent>
      )}
    </Dialog>
  );
}

export function ExchangeRateLookupFailureDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}): ReactElement {
  const { t } = useTranslation();

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ display: 'flex', justifyContent: 'space-between' }}>
        {t('UN Exchange Rate Check Unavailable')}
        <IconButton aria-label={t('Close')} onClick={onClose}>
          <CloseIcon />
        </IconButton>
      </DialogTitle>
      <DialogContent>
        <Typography>
          {t(
            'The latest UN exchange rate could not be checked due to a technical issue or service unavailability. Authorization proceeded using the currently applied rate.',
          )}
        </Typography>
      </DialogContent>
    </Dialog>
  );
}
