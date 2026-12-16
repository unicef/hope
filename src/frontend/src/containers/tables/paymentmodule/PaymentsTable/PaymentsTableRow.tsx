import { BlackLink } from '@components/core/BlackLink';
import { StatusBox } from '@components/core/StatusBox';
import { ClickableTableRow } from '@components/core/Table/ClickableTableRow';
import { WarningTooltip } from '@components/core/WarningTooltip';
import { useBaseUrl } from '@hooks/useBaseUrl';
import CheckCircleOutlineRoundedIcon from '@mui/icons-material/CheckCircleOutlineRounded';
import ErrorOutlineRoundedIcon from '@mui/icons-material/ErrorOutlineRounded';
import { Box, Chip, TableCell } from '@mui/material';
import type { PaymentList } from '@restgenerated/models/PaymentList';
import type { NotEligiblePaymentList } from '@restgenerated/models/NotEligiblePaymentList';
import {
  displayNameWithLatin,
  formatCurrencyWithSymbol,
  opacityToHex,
  paymentStatusDisplayMap,
  paymentStatusToColor,
  renderSomethingOrDash,
} from '@utils/utils';
import { PaymentStatusEnum } from '@restgenerated/models/PaymentStatusEnum';
import type { ReactElement, SyntheticEvent } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { hasPermissions, PERMISSIONS } from '../../../../config/permissions';
import { useProgramContext } from 'src/programContext';

const OrangeError = styled(ErrorOutlineRoundedIcon)`
  color: ${({ theme }) => theme.hctPalette.orange};
`;

const RedError = styled(ErrorOutlineRoundedIcon)`
  color: ${({ theme }) => theme.hctPalette.red};
`;

const GreenCheck = styled(CheckCircleOutlineRoundedIcon)`
  color: ${({ theme }) => theme.hctPalette.green};
`;

const RoutedBox = styled.div`
  color: ${({ theme }) => theme.hctPalette.red};
  background-color: ${({ theme }) =>
    `${theme.hctPalette.red}${opacityToHex(0.15)}`};
  border-radius: 16px;
  font-family: Roboto;
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 1.2px;
  line-height: 16px;
  padding: ${({ theme }) => theme.spacing(1)};
  text-align: center;
  margin-right: 20px;
`;

interface PaymentsTableRowProps {
  payment: PaymentList | NotEligiblePaymentList;
  canViewDetails: boolean;
  onWarningClick?: (payment: PaymentList) => void;
  permissions;
  showIneligibilityCauses?: boolean;
}

export function PaymentsTableRow({
  payment,
  canViewDetails,
  onWarningClick,
  permissions,
  showIneligibilityCauses = false,
}: PaymentsTableRowProps): ReactElement {
  const { t } = useTranslation();
  const { baseUrl } = useBaseUrl();
  const { isSocialDctType } = useProgramContext();
  const paymentDetailsPath = `/${baseUrl}/payment-module/payments/${payment.id}`;
  const householdDetailsPath = `/${baseUrl}/population/household/${payment.householdId}`;
  const individualDetailsPath = isSocialDctType
    ? `/${baseUrl}/population/people/${payment.peopleIndividual?.id}`
    : `/${baseUrl}/population/individuals/${payment.peopleIndividual?.id}`;
  const collectorDetailsPath = `/${baseUrl}/population/individuals/${payment.collectorId}`;

  const handleDialogWarningOpen = (e: SyntheticEvent<HTMLDivElement>): void => {
    e.stopPropagation();
    onWarningClick(payment);
  };

  const renderDeliveredQuantity = (): ReactElement => {
    const { deliveredQuantity, currency, deliveredQuantityUsd, status } =
      payment;
    if (isSocialDctType && status === PaymentStatusEnum.TRANSACTION_ERRONEOUS) {
      return <RoutedBox>UNSUCCESSFUL</RoutedBox>;
    }
    if (deliveredQuantity === null) {
      return <>-</>;
    }
    return (
      <>
        {`${formatCurrencyWithSymbol(deliveredQuantity, currency)}
        (${formatCurrencyWithSymbol(deliveredQuantityUsd, 'USD')})`}
      </>
    );
  };

  const renderMark = (): ReactElement => {
    const { deliveredQuantity, entitlementQuantity } = payment;

    if (deliveredQuantity === null) {
      return <></>;
    }
    if (Number(deliveredQuantity) === 0) {
      return <RedError />;
    }
    if (deliveredQuantity === entitlementQuantity) {
      return <GreenCheck />;
    }
    return <OrangeError />;
  };

  // Removed unused navigate

  return (
    <ClickableTableRow
      hover
      role="checkbox"
      key={payment.id}
      data-cy={`payment-row-${payment.unicefId}`}
    >
      <TableCell align="left">
        {(payment.paymentPlanHardConflicted ||
          payment.paymentPlanSoftConflicted) && (
          <WarningTooltip
            handleClick={(e) => handleDialogWarningOpen(e)}
            message={t(
              isSocialDctType
                ? 'This individual is also included in other Payment Plans. Click this icon to view details.'
                : 'This household is also included in other Payment Plans. Click this icon to view details.',
            )}
            confirmed={payment.paymentPlanHardConflicted}
          />
        )}
      </TableCell>
      <TableCell data-cy="payment-id-cell" align="left">
        {canViewDetails ? (
          <BlackLink
            to={paymentDetailsPath}
            state={{ parentId: payment.parentId }}
          >
            {payment.unicefId}
          </BlackLink>
        ) : (
          payment.unicefId
        )}
      </TableCell>
      {isSocialDctType ? (
        <>
          <TableCell align="left">
            {canViewDetails ? (
              <BlackLink to={individualDetailsPath}>
                {payment.peopleIndividual?.unicefId}
              </BlackLink>
            ) : (
              payment.peopleIndividual?.unicefId
            )}
          </TableCell>
          <TableCell align="left">
            {canViewDetails ? (
              <BlackLink to={individualDetailsPath}>
                {displayNameWithLatin(payment.peopleIndividual, 'fullName')}
              </BlackLink>
            ) : (
              displayNameWithLatin(payment.peopleIndividual, 'fullName')
            )}
          </TableCell>
        </>
      ) : (
        <>
          <TableCell align="left">
            {canViewDetails ? (
              <BlackLink to={householdDetailsPath}>
                {payment.householdUnicefId}
              </BlackLink>
            ) : (
              payment.householdUnicefId
            )}
          </TableCell>
          {!showIneligibilityCauses && (
            <TableCell align="left">{payment.householdSize}</TableCell>
          )}
        </>
      )}
      {!showIneligibilityCauses && (
        <TableCell align="left">
          {renderSomethingOrDash(payment.householdAdmin2)}
        </TableCell>
      )}
      {!isSocialDctType && (
        <>
          <TableCell align="left">
            {canViewDetails && payment.snapshotCollectorFullName ? (
              <BlackLink to={collectorDetailsPath}>
                {`${payment.snapshotCollectorFullName} (${payment.collectorTypeDisplay})`}
              </BlackLink>
            ) : payment.snapshotCollectorFullName ? (
              `${payment.snapshotCollectorFullName} (${payment.collectorTypeDisplay})`
            ) : (
              '-'
            )}
          </TableCell>
        </>
      )}
      {!showIneligibilityCauses && (
        <TableCell align="left">
          {payment.fspName ? payment.fspName : '-'}
        </TableCell>
      )}
      <TableCell data-cy="entitlement-quantity-cell" align="left">
        {payment.entitlementQuantity != null &&
        Number(payment.entitlementQuantity) >= 0
          ? `${formatCurrencyWithSymbol(
              payment.entitlementQuantity,
              payment.currency,
              payment.currencyVisionCode,
            )} (${formatCurrencyWithSymbol(
              payment.entitlementQuantityUsd,
              'USD',
            )})`
          : '-'}
      </TableCell>
      {!showIneligibilityCauses && (
        <TableCell data-cy="delivered-quantity-cell" align="left">
          {renderDeliveredQuantity()}
        </TableCell>
      )}
      <TableCell>
        <StatusBox
          status={payment.status}
          statusToColor={paymentStatusToColor}
          statusNameMapping={paymentStatusDisplayMap}
        />
      </TableCell>
      {showIneligibilityCauses && (
        <TableCell data-cy="ineligibility-causes-cell">
          {'conflicted' in payment && (
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1 }}>
              {payment.conflicted && (
                <Chip
                  color="error"
                  label={t('Hard Conflict')}
                  size="small"
                  variant="outlined"
                />
              )}
              {payment.excluded && (
                <Chip
                  color="error"
                  label={t('Manual Exclusion')}
                  size="small"
                  variant="outlined"
                />
              )}
              {!payment.hasValidWallet && (
                <Chip
                  color="error"
                  label={t('Invalid Wallet')}
                  size="small"
                  variant="outlined"
                />
              )}
            </Box>
          )}
        </TableCell>
      )}
      {!showIneligibilityCauses &&
        hasPermissions(PERMISSIONS.PM_VIEW_FSP_AUTH_CODE, permissions) && (
          <TableCell data-cy="fsp-auth-code-cell" align="left">
            {payment.fspAuthCode || '-'}
          </TableCell>
        )}
      {!showIneligibilityCauses && <TableCell>{renderMark()}</TableCell>}
    </ClickableTableRow>
  );
}
