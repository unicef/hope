import React from 'react';
import {
  TableContainer,
  Paper,
  Table,
  TableHead,
  TableRow,
  TableCell,
  TableBody,
} from '@mui/material';
import { BlackLink } from '@components/core/BlackLink';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { useTranslation } from 'react-i18next';
import {
  GRIEVANCE_CATEGORIES_NAMES,
  GRIEVANCE_ISSUE_TYPES_NAMES,
  GRIEVANCE_TICKET_STATES_NAMES,
} from '@utils/constants';
import { getGrievanceDetailsPath } from '@components/grievances/utils/createGrievanceUtils';
import type { PaginatedGrievanceTicketListList } from '@restgenerated/models/PaginatedGrievanceTicketListList';
import type { GrievanceTicketList } from '@restgenerated/models/GrievanceTicketList';
import { getPersonDetailsPath, isSocialWorkerProgram } from './personPaths';

interface GRVDataTableProps {
  grvData: PaginatedGrievanceTicketListList;
}

const GRVDataTable: React.FC<GRVDataTableProps> = ({ grvData }) => {
  const { baseUrl, businessArea } = useBaseUrl();
  const { t } = useTranslation();
  return (
    <TableContainer component={Paper} sx={{ mt: 2 }}>
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>{t('Ticket ID')}</TableCell>
            <TableCell>{t('Status')}</TableCell>
            <TableCell>{t('Category')}</TableCell>
            <TableCell>{t('Issue Type')}</TableCell>
            <TableCell>{t('Programme Name')}</TableCell>
            <TableCell>{t('Household ID')}</TableCell>
            <TableCell>{t('Individual ID')}</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {grvData.results && grvData.results.length > 0 ? (
            grvData.results.map((grv: GrievanceTicketList) => {
              const grvDetailsPath = getGrievanceDetailsPath(
                grv.id,
                grv.category,
                baseUrl,
              );
              const socialWorkerProgram = isSocialWorkerProgram(
                grv.programs?.[0],
              );
              const individualDetailsPath = getPersonDetailsPath(
                businessArea,
                grv.programs?.[0]?.code,
                grv.individualId,
                socialWorkerProgram,
              );
              const householdDetailsPath = `/${businessArea}/programs/${grv.programs?.[0]?.code}/population/household/${grv.householdId}`;
              const programDetailsPath = `/${baseUrl}/details/${grv.programs?.[0]?.code}`;
              return (
                <TableRow key={grv.id} hover>
                  <TableCell>
                    <BlackLink to={grvDetailsPath}>{grv.unicefId}</BlackLink>
                  </TableCell>
                  <TableCell>
                    {GRIEVANCE_TICKET_STATES_NAMES[grv.status ?? '']}
                  </TableCell>
                  <TableCell>
                    {GRIEVANCE_CATEGORIES_NAMES[grv.category]}
                  </TableCell>
                  <TableCell>
                    {GRIEVANCE_ISSUE_TYPES_NAMES[grv.issueType ?? '']}
                  </TableCell>
                  <TableCell>
                    <BlackLink to={programDetailsPath}>
                      {grv.programs?.[0]?.name}
                    </BlackLink>
                  </TableCell>
                  <TableCell>
                    {!socialWorkerProgram && grv?.householdUnicefId ? (
                      <BlackLink to={householdDetailsPath}>
                        {grv?.householdUnicefId}
                      </BlackLink>
                    ) : (
                      '-'
                    )}
                  </TableCell>
                  <TableCell>
                    {grv?.individualUnicefId ? (
                      <BlackLink to={individualDetailsPath}>
                        {grv?.individualUnicefId}
                      </BlackLink>
                    ) : (
                      '-'
                    )}
                  </TableCell>
                </TableRow>
              );
            })
          ) : (
            <TableRow>
              <TableCell colSpan={4}>{t('No results found')}</TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
    </TableContainer>
  );
};

export default GRVDataTable;
