import type { Dispatch, FC, SetStateAction } from 'react';
import { useState } from 'react';
import { BaseSection } from '@components/core/BaseSection';
import type { PaginatedPaymentPlanManagerialList } from '@restgenerated/models/PaginatedPaymentPlanManagerialList';
import type {
  BulkActionMutation,
  SelectAllHandler,
  SelectHandler,
} from './types';
import {
  Table,
  TableContainer,
  TableCell,
  TableHead,
  TableRow,
  Checkbox,
  Box,
  TableSortLabel,
  TableBody,
  InputAdornment,
  TextField,
} from '@mui/material';
import SearchIcon from '@mui/icons-material/Search';
import { useTranslation } from 'react-i18next';
import { ApprovePaymentPlansModal } from '@components/managerialConsole/ApprovePaymentPlansModal';
import { UniversalMoment } from '@components/core/UniversalMoment';
import { useSnackbar } from '@hooks/useSnackBar';
import { BlackLink } from '@components/core/BlackLink';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { ProgramSelect, useSortAndFilter } from './useSortAndFilter';
import { getVisibleSelection } from './visibleSelection';
import { showApiErrorMessages } from '@utils/utils';
import { responsiveValue } from 'src/responsive';

interface ApprovalSectionProps {
  selectedApproved: string[];
  setSelectedApproved: Dispatch<SetStateAction<string[]>>;
  handleSelect: SelectHandler;
  handleSelectAll: SelectAllHandler;
  inApprovalData: PaginatedPaymentPlanManagerialList;
  bulkAction: BulkActionMutation;
  enableSearch?: boolean;
}

export const ApprovalSection: FC<ApprovalSectionProps> = ({
  selectedApproved,
  setSelectedApproved,
  handleSelect,
  handleSelectAll,
  inApprovalData,
  bulkAction,
  enableSearch = false,
}) => {
  const { t } = useTranslation();
  const { businessArea } = useBaseUrl();
  const { showMessage } = useSnackbar();
  const [searchText, setSearchText] = useState('');

  const {
    sortField,
    sortDirection,
    selectedProgram,
    setSelectedProgram,
    handleSort,
    sortRows,
    filterRows,
  } = useSortAndFilter({ initialSortField: null, initialSortDirection: 'asc' });

  const programs = inApprovalData?.results?.reduce<string[]>((acc, row) => {
    if (!acc.includes(row.program)) {
      acc.push(row.program);
    }
    return acc;
  }, []);

  const columns = [
    {
      field: 'unicefId',
      headerName: t('Payment Plan ID'),
      width: 200,
      renderCell: (params) => (
        <BlackLink
          to={`/${businessArea}/programs/${params.row.programCode}/payment-module/payment-plans/${params.row.id}`}
          newTab={true}
        >
          {params.value}
        </BlackLink>
      ),
    },
    { field: 'name', headerName: t('Name'), width: 200 },
    { field: 'program', headerName: t('Programme Name'), width: 200 },
    {
      field: 'lastApprovalProcessDate',
      headerName: t('Last Modified Date'),
      width: 200,
      renderCell: (params) => <UniversalMoment>{params.value}</UniversalMoment>,
    },
    {
      field: 'lastApprovalProcessBy',
      headerName: t('Sent for Approval by'),
      width: 200,
    },
  ];

  const filteredRows = filterRows(
    inApprovalData?.results || [],
    'lastApprovalProcessDate',
    searchText,
    columns,
  );
  const sortedRows = sortRows(filteredRows);

  const {
    visibleIds,
    visibleSelectedIds,
    selectedPlansUnicefIds,
    allSelected,
  } = getVisibleSelection(sortedRows, selectedApproved);

  const handleSelectAllApproved = () => {
    handleSelectAll(visibleIds, visibleSelectedIds, setSelectedApproved);
  };

  // Drop the selection so plans hidden by the filter do not come back selected.
  const handleProgramChange = (program: string) => {
    setSelectedProgram(program);
    setSelectedApproved([]);
  };

  const handleSearchChange = (text: string) => {
    setSearchText(text);
    setSelectedApproved([]);
  };

  const title = t('Payment Plans pending for Approval');

  const buttons = (
    <>
      {enableSearch && (
        <TextField
          label="Search"
          value={searchText}
          data-cy="search-approval"
          size="small"
          onChange={(e) => handleSearchChange(e.target.value)}
          slotProps={{
            input: {
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon />
                </InputAdornment>
              ),
            },
          }}
        />
      )}
      <ApprovePaymentPlansModal
        selectedPlansIds={visibleSelectedIds}
        selectedPlansUnicefIds={selectedPlansUnicefIds}
        onApprove={async (_, comment) => {
          try {
            await bulkAction.mutateAsync({
              ids: visibleSelectedIds,
              action: 'APPROVE',
              comment: comment,
            });
            showMessage(t('Payment Plan(s) Approved'));
            setSelectedApproved([]);
          } catch (e) {
            showApiErrorMessages(e, showMessage);
          }
        }}
      />
    </>
  );

  return (
    <BaseSection title={title} buttons={buttons}>
      <TableContainer>
        <Table sx={{ minWidth: responsiveValue<number | string>(700, 'auto') }}>
          <TableHead>
            <TableRow>
              <TableCell padding="checkbox" style={{ width: '10%' }}>
                <Box sx={{ flex: 1 }}>
                  <Checkbox
                    data-cy="select-all-approval"
                    checked={allSelected}
                    onClick={handleSelectAllApproved}
                  />
                </Box>
              </TableCell>
              {columns.map((column) => (
                <TableCell key={column.field}>
                  {column.field === 'program' ? (
                    <ProgramSelect
                      dataCy="program-select-approval"
                      selectedProgram={selectedProgram}
                      setSelectedProgram={handleProgramChange}
                      programs={programs}
                    />
                  ) : (
                    <TableSortLabel
                      active={sortField === column.field}
                      direction={sortDirection}
                      onClick={() => handleSort(column.field)}
                    >
                      {column.headerName}
                    </TableSortLabel>
                  )}
                </TableCell>
              ))}
            </TableRow>
          </TableHead>
          <TableBody>
            {sortedRows.map((row) => (
              <TableRow
                key={row.id}
                data-cy={`row-approval-${row.unicefId}`}
              >
                <TableCell padding="checkbox">
                  <Checkbox
                    data-cy="select-approval"
                    checked={visibleSelectedIds.includes(row.id)}
                    onChange={() =>
                      handleSelect(
                        visibleSelectedIds,
                        setSelectedApproved,
                        row.id,
                      )
                    }
                  />
                </TableCell>
                {columns.map((column) => (
                  <TableCell
                    data-cy="column-field"
                    key={column.field}
                    align="left"
                  >
                    {column.renderCell
                      ? column.renderCell({ value: row[column.field], row })
                      : row[column.field]}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </BaseSection>
  );
};
