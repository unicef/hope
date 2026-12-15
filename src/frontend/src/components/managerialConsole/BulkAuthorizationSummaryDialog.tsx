import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  Typography,
} from '@mui/material';
import type { PaymentPlanBulkAuthorizationResponse } from '@restgenerated/models/PaymentPlanBulkAuthorizationResponse';
import type { ReactElement } from 'react';
import { useTranslation } from 'react-i18next';

interface BulkAuthorizationSummaryDialogProps {
  summary: PaymentPlanBulkAuthorizationResponse | null;
  onClose: () => void;
}

const formatRate = (rate: string): string =>
  rate.includes('.') ? rate.replace(/0+$/, '').replace(/\.$/, '') : rate;

const formatUsd = (amount: string): string =>
  `USD ${Number(amount).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;

export function BulkAuthorizationSummaryDialog({
  summary,
  onClose,
}: BulkAuthorizationSummaryDialogProps): ReactElement {
  const { t } = useTranslation();
  const results = summary?.results ?? [];
  const updatedCount = results.filter(
    (result) => result.authorizationRateUpdate,
  ).length;
  const failedCount = results.filter(
    (result) => result.authorizationRateLookupFailed,
  ).length;
  const customCount = results.filter(
    (result) => result.customExchangeRate,
  ).length;
  const unchangedCount =
    results.length - updatedCount - failedCount - customCount;

  return (
    <Dialog
      open={summary !== null}
      onClose={onClose}
      maxWidth="md"
      fullWidth
      scroll="paper"
      aria-labelledby="bulk-authorization-summary-title"
    >
      <DialogTitle id="bulk-authorization-summary-title">
        {t('Bulk authorization completed')}
      </DialogTitle>
      <DialogContent dividers sx={{ maxHeight: '70vh' }}>
        <Typography sx={{ mb: 1 }}>
          {t('Authorized Payment Plans')}: {results.length}
        </Typography>
        <Stack
          direction="row"
          spacing={1}
          useFlexGap
          sx={{ mb: 3, flexWrap: 'wrap' }}
        >
          <Chip label={`${t('Rates updated')}: ${updatedCount}`} size="small" />
          <Chip
            label={`${t('Rate checks unavailable')}: ${failedCount}`}
            size="small"
          />
          <Chip
            label={`${t('Rates unchanged')}: ${unchangedCount}`}
            size="small"
          />
          <Chip label={`${t('Custom rates')}: ${customCount}`} size="small" />
        </Stack>
        <Stack spacing={2}>
          {results.map((result) => {
            const update = result.authorizationRateUpdate;
            const status = result.authorizationRateLookupFailed
              ? t('UN rate check unavailable')
              : update
                ? t('Rate updated')
                : result.customExchangeRate
                  ? t('Custom rate')
                  : t('Rate unchanged');

            return (
              <Box
                key={result.id}
                sx={{
                  border: 1,
                  borderColor: 'divider',
                  borderRadius: 1,
                  p: 2,
                }}
              >
                <Stack
                  direction={{ xs: 'column', sm: 'row' }}
                  spacing={1}
                  sx={{
                    justifyContent: 'space-between',
                    alignItems: { xs: 'flex-start', sm: 'center' },
                    mb: update || result.authorizationRateLookupFailed ? 2 : 0,
                  }}
                >
                  <Typography variant="subtitle1">
                    {result.unicefId || result.id} — {result.name}
                  </Typography>
                  <Chip label={status} size="small" />
                </Stack>
                {update && (
                  <Stack spacing={1}>
                    <Typography>
                      {t('Original rate')}:{' '}
                      {update.originalRate === null
                        ? t('No previous rate recorded')
                        : `1 USD = ${formatRate(update.originalRate)} ${result.currencyVisionCode ?? ''}`.trim()}
                    </Typography>
                    <Typography>
                      {t('Original rate applied on')}:{' '}
                      {update.lastChangedOn ?? t('Date unavailable')}
                    </Typography>
                    <Typography>
                      {t('Latest UN rate')}:{' '}
                      {`1 USD = ${formatRate(update.latestRate)} ${result.currencyVisionCode ?? ''}`.trim()}
                    </Typography>
                    <Typography>
                      {t('Original USD total')}:{' '}
                      {formatUsd(update.originalTotalUsd)}
                    </Typography>
                    <Typography>
                      {t('Latest USD total')}:{' '}
                      {formatUsd(update.latestTotalUsd)}
                    </Typography>
                    <Typography>
                      {t('Difference in total USD amount')}:{' '}
                      {Number(update.differenceUsd) < 0 ? '-' : '+'}
                      {formatUsd(
                        String(Math.abs(Number(update.differenceUsd))),
                      )}
                    </Typography>
                  </Stack>
                )}
                {result.authorizationRateLookupFailed && (
                  <Alert severity="info">
                    {t(
                      'The latest UN exchange rate could not be checked due to a technical issue or service unavailability. Authorization proceeded using the currently applied rate.',
                    )}
                  </Alert>
                )}
              </Box>
            );
          })}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{t('Close')}</Button>
      </DialogActions>
    </Dialog>
  );
}
