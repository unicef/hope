import { BlackLink } from '@components/core/BlackLink';
import { StatusBox } from '@components/core/StatusBox';
import { ClickableTableRow } from '@components/core/Table/ClickableTableRow';
import { UniversalMoment } from '@components/core/UniversalMoment';
import { LinkedPaymentPlansModal } from '@containers/pages/paymentmodule/ProgramCycle/ProgramCycleDetails/LinkedPaymentPlansModal';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { usePaymentPlanTypeLabel } from '@hooks/usePaymentPlanTypeLabel';
import { TableCell } from '@mui/material';
import type { PaymentPlanList } from '@restgenerated/models/PaymentPlanList';
import { PlanTypeEnum } from '@restgenerated/models/PlanTypeEnum';
import {
  formatCurrencyCode,
  formatCurrencyWithSymbol,
  paymentPlanStatusToColor,
} from '@utils/utils';
import type { ReactElement } from 'react';
import { useNavigate } from 'react-router-dom';
import { useProgramContext } from 'src/programContext';

interface PaymentPlanTableRowProps {
  plan: PaymentPlanList;
  canViewDetails: boolean;
}

export const PaymentPlanTableRow = ({
  plan,
  canViewDetails,
}: PaymentPlanTableRowProps): ReactElement => {
  const navigate = useNavigate();
  const { baseUrl } = useBaseUrl();
  const { isSocialDctType } = useProgramContext();
  const tag = plan.exportTag;
  const getPlanTypeLabel = usePaymentPlanTypeLabel();
  const paymentPlanPath = `/${baseUrl}/payment-module/${
    plan.planType === PlanTypeEnum.FOLLOW_UP
      ? 'followup-payment-plans'
      : 'payment-plans'
  }/${plan.id}`;
  const planTypePrefix =
    plan.planType && plan.planType !== PlanTypeEnum.REGULAR
      ? `${getPlanTypeLabel(plan.planType)}: `
      : '';
  const handleClick = (): void => {
    navigate(paymentPlanPath);
  };

  return (
    <ClickableTableRow
      hover
      onClick={canViewDetails ? handleClick : undefined}
      role="checkbox"
      key={plan.id}
      data-cy={`payment-plan-row-${plan.unicefId}`}
    >
      <TableCell align="left" sx={{ paddingLeft: 4 }}>
        {planTypePrefix}
        {canViewDetails ? (
          <BlackLink to={paymentPlanPath}>{plan.unicefId}</BlackLink>
        ) : (
          plan.unicefId
        )}
      </TableCell>
      <TableCell align="left">
        <StatusBox
          status={plan.status}
          statusToColor={paymentPlanStatusToColor}
        />
      </TableCell>
      <TableCell align="left">{plan.name}</TableCell>
      <TableCell align="left">
        {isSocialDctType
          ? plan.totalIndividualsCount || '-'
          : plan.totalHouseholdsCount || '-'}
      </TableCell>
      <TableCell align="left">
        {formatCurrencyCode(plan.currency, plan.currencyVisionCode)}
      </TableCell>
      <TableCell align="right">
        {`${formatCurrencyWithSymbol(
          Number(plan.totalEntitledQuantity),
          plan.currency,
          plan.currencyVisionCode,
        )}`}
      </TableCell>
      <TableCell align="right">
        {`${formatCurrencyWithSymbol(
          Number(plan.totalDeliveredQuantity),
          plan.currency,
          plan.currencyVisionCode,
        )}`}
      </TableCell>
      <TableCell align="right">
        {`${formatCurrencyWithSymbol(
          Number(plan.totalUndeliveredQuantity),
          plan.currency,
          plan.currencyVisionCode,
        )}`}
      </TableCell>
      <TableCell align="left">
        <UniversalMoment>{plan.dispersionStartDate}</UniversalMoment>
      </TableCell>
      <TableCell align="left">
        <UniversalMoment>{plan.dispersionEndDate}</UniversalMoment>
      </TableCell>
      <TableCell align="left">
        {tag && plan.paymentPlanGroup?.id ? (
          <BlackLink
            to={`/${baseUrl}/payment-module/groups/${plan.paymentPlanGroup.id}/batches/${tag}`}
          >
            {tag}
          </BlackLink>
        ) : (
          '-'
        )}
      </TableCell>
      <TableCell align="left">
        <LinkedPaymentPlansModal
          paymentPlan={plan}
          canViewDetails={canViewDetails}
        />
      </TableCell>
    </ClickableTableRow>
  );
};
