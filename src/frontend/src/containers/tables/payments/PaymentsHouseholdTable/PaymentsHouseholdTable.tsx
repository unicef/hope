import { Box } from '@mui/material';
import withErrorBoundary from '@components/core/withErrorBoundary';
import { UniversalRestTable } from '@components/rest/UniversalRestTable/UniversalRestTable';
import { useBaseUrl } from '@hooks/useBaseUrl';
import type { HouseholdDetail } from '@restgenerated/models/HouseholdDetail';
import type { PaginatedPaymentListList } from '@restgenerated/models/PaginatedPaymentListList';
import type { PaymentList } from '@restgenerated/models/PaymentList';
import type { CountResponse } from '@restgenerated/models/CountResponse';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { createApiParams } from '@utils/apiUtils';
import { adjustHeadCells } from '@utils/utils';
import type { ReactElement } from 'react';
import { useMemo } from 'react';
import { usePersistedCount } from '@hooks/usePersistedCount';
import { useTableState } from '@hooks/useTableState';
import { useTranslation } from 'react-i18next';
import { useProgramContext } from 'src/programContext';
import { headCells, headCellsPeople } from './PaymentsHouseholdTableHeadCells';
import { PaymentsHouseholdTableRow } from './PaymentsHouseholdTableRow';

interface PaymentsHouseholdTableProps {
  household?: HouseholdDetail;
  openInNewTab?: boolean;
  businessArea: string;
  canViewPaymentRecordDetails: boolean;
}
function PaymentsHouseholdTable({
  household,
  openInNewTab = false,
  businessArea,
  canViewPaymentRecordDetails,
}: PaymentsHouseholdTableProps): ReactElement {
  const { t } = useTranslation();
  const { programId } = useBaseUrl();
  const table = useTableState();
  const { page } = table;
  const paymentsListParams = useMemo(
    () =>
      createApiParams(
        {
          businessAreaSlug: businessArea,
          programCode: programId,
          id: household?.id,
        },
        table.paginationParams,
      ),
    [businessArea, programId, household?.id, table.paginationParams],
  );
  const {
    data: paymentsData,
    isLoading,
    isFetching,
    error,
  } = useQuery<PaginatedPaymentListList>({
    queryKey: restQueryKey(
      RestService.restBusinessAreasProgramsHouseholdsPaymentsList,
      paymentsListParams,
    ),
    queryFn: () => {
      return RestService.restBusinessAreasProgramsHouseholdsPaymentsList(
        paymentsListParams,
      );
    },
    placeholderData: keepPreviousData,
  });

  const paymentsCountParams = {
    businessAreaSlug: businessArea,
    programCode: programId,
    id: household?.id,
  };
  const { data: countData } = useQuery<CountResponse>({
    queryKey: restQueryKey(
      RestService.restBusinessAreasProgramsHouseholdsPaymentsCountRetrieve,
      paymentsCountParams,
    ),
    queryFn: () =>
      RestService.restBusinessAreasProgramsHouseholdsPaymentsCountRetrieve(
        paymentsCountParams,
      ),
    enabled: page === 0,
  });
  const { selectedProgram, isSocialDctType } = useProgramContext();
  const beneficiaryGroup = selectedProgram?.beneficiaryGroup;

  const replacements = {
    hohFullName: (_beneficiaryGroup) =>
      `Head of ${_beneficiaryGroup?.groupLabel}`,
    fullName: (_beneficiaryGroup) => `${_beneficiaryGroup?.memberLabel}`,
    relationship: (_beneficiaryGroup) =>
      `Relationship to Head of ${_beneficiaryGroup?.groupLabel}`,
  };

  const adjustedHeadCells = isSocialDctType
    ? headCellsPeople
    : adjustHeadCells(headCells, beneficiaryGroup, replacements);

  const itemsCount = usePersistedCount(page, countData);

  return (
    <Box data-cy="payments-household-table">
      <UniversalRestTable
        title={t('Payments')}
        headCells={adjustedHeadCells}
        data={paymentsData}
        error={error}
        isLoading={isLoading}
        isFetching={isFetching}
        tableState={table}
        itemsCount={itemsCount}
        renderRow={(row: PaymentList) => (
          <PaymentsHouseholdTableRow
            key={row.id}
            payment={row}
            openInNewTab={openInNewTab}
            canViewDetails={canViewPaymentRecordDetails}
          />
        )}
      />
    </Box>
  );
}
export default withErrorBoundary(
  PaymentsHouseholdTable,
  'PaymentsHouseholdTable',
);
