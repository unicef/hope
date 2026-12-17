import { Box, Grid } from '@mui/material';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { DividerLine } from '@core/DividerLine';
import { AcceptanceProcessStepper } from './AcceptanceProcessStepper/AcceptanceProcessStepper';
import { GreyInfoCard } from './GreyInfoCard';
import { UniversalMoment } from '@core/UniversalMoment';
import type { ReactElement } from 'react';
import type { PaymentPlanDetail } from '@restgenerated/models/PaymentPlanDetail';
import { PaymentPlanStatusEnum } from '@restgenerated/models/PaymentPlanStatusEnum';
import { responsiveValue, ResponsiveGrid } from 'src/responsive';

const StyledBox = styled(Box)`
  width: 100%;
`;

const GreyText = styled.div`
  color: #9e9e9e;
`;

const GreyBox = styled(Box)`
  background-color: #f4f5f6;
`;

interface AcceptanceProcessRowProps {
  acceptanceProcess: PaymentPlanDetail['approvalProcess'][number];
  paymentPlan: PaymentPlanDetail;
}

export function AcceptanceProcessRow({
  acceptanceProcess,
  paymentPlan,
}: AcceptanceProcessRowProps): ReactElement {
  const { t } = useTranslation();
  const {
    actions,
    sentForApprovalDate,
    sentForApprovalBy,
    sentForAuthorizationDate,
    sentForAuthorizationBy,
    sentForFinanceReleaseDate,
    sentForFinanceReleaseBy,
    rejectedOn,
  } = acceptanceProcess;

  const { approvalProcess } = paymentPlan;

  const getRejectedOnString = (stage: string): string => {
    switch (stage) {
      case 'IN_APPROVAL':
        return t('Rejected in Approval stage');
      case 'IN_AUTHORIZATION':
        return t('Rejected in Authorization stage');
      case 'IN_REVIEW':
        return t('Rejected in Finance Release stage');

      default:
        return '';
    }
  };

  const isClosed = paymentPlan.status === PaymentPlanStatusEnum.CLOSED;

  return (
    <StyledBox
      sx={{
        m: responsiveValue(2, 5),
      }}
    >
      <AcceptanceProcessStepper
        acceptanceProcess={acceptanceProcess}
        paymentPlan={paymentPlan}
      />
      <Grid container>
        <ResponsiveGrid size="quarter">
          {actions?.approval?.length > 0 && (
            <GreyInfoCard
              topMessage={`Sent for approval by ${sentForApprovalBy}`}
              topDate={sentForApprovalDate}
              approvals={actions.approval}
              author={sentForApprovalBy}
            />
          )}
        </ResponsiveGrid>
        <ResponsiveGrid size="quarter">
          {actions.authorization.length > 0 && (
            <GreyInfoCard
              topMessage={`Sent for authorization by ${sentForAuthorizationBy}`}
              topDate={sentForAuthorizationDate}
              approvals={actions.authorization}
              author={sentForAuthorizationBy}
            />
          )}
        </ResponsiveGrid>
        <ResponsiveGrid size="quarter">
          {actions.financeRelease.length > 0 && (
            <GreyInfoCard
              topMessage={`Sent for review by ${sentForFinanceReleaseBy}`}
              topDate={sentForFinanceReleaseDate}
              approvals={actions.financeRelease}
              author={sentForFinanceReleaseBy}
            />
          )}
        </ResponsiveGrid>
        <ResponsiveGrid size="quarter">
          {isClosed && (
            <Box
              sx={{
                display: 'flex',
                flexDirection: 'column',
              }}
            >
              <GreyBox
                data-cy="finance-closure-card"
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  mx: responsiveValue(0, 3),
                  p: 3,
                }}
              >
                {t('Closed by')}{' '}
                <span data-cy="finance-closure-closed-by">
                  {paymentPlan.closedBy}
                </span>
                <Box
                  sx={{
                    ml: 1,
                  }}
                >
                  <GreyText>
                    {t('on')}{' '}
                    <UniversalMoment>{paymentPlan.statusDate}</UniversalMoment>
                  </GreyText>
                </Box>
              </GreyBox>
            </Box>
          )}
        </ResponsiveGrid>
        {actions.reject.length > 0 && (
          <Grid container>
            <Grid size={{ xs: 12 }}>
              <GreyInfoCard
                topMessage={getRejectedOnString(rejectedOn)}
                topDate={actions.reject[0]?.createdAt}
                approvals={actions.reject}
              />
            </Grid>
          </Grid>
        )}
      </Grid>
      {approvalProcess.length > 1 && <DividerLine />}
    </StyledBox>
  );
}
