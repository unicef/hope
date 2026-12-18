import { LabelizedField } from '@components/core/LabelizedField';
import { Title } from '@components/core/Title';
import { Info } from '@mui/icons-material';
import {
  Box,
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import type { HouseholdDetail } from '@restgenerated/models/HouseholdDetail';
import type { ReactElement } from 'react';
import { useTranslation } from 'react-i18next';
import { useProgramContext } from 'src/programContext';
import { responsiveValue } from 'src/responsive';
import styled from 'styled-components';

const GreyTableCell = styled(TableCell)`
  background-color: #eeeeee;
`;
const OverviewPaper = styled(Paper)`
  margin: 20px 20px 0 20px;
`;

export interface HouseholdCompositionTableProps {
  household: HouseholdDetail;
}

type Count = number | null | undefined;

// counts come from individual records, so null (not collected) and 0
// both mean "nothing to show" and render as a dash
const format = (value: Count): string => (value ? String(value) : '-');

export function HouseholdCompositionTable({
  household,
}: HouseholdCompositionTableProps): ReactElement {
  const { t } = useTranslation();
  const { selectedProgram } = useProgramContext();
  const beneficiaryGroup = selectedProgram?.beneficiaryGroup;
  const title = t(
    `${beneficiaryGroup?.memberLabelPlural} Reported by Data Subjects`,
  );
  const rows: {
    ageGroup: string;
    female: Count;
    femaleDisabled: Count;
    pregnant?: Count;
    male: Count;
    maleDisabled: Count;
    dataCy?: string;
  }[] = [
    {
      ageGroup: '0 - 5',
      dataCy: 'row05',
      female: household?.kabFemaleAgeGroup05Count,
      femaleDisabled: household?.kabFemaleAgeGroup05DisabledCount,
      male: household?.kabMaleAgeGroup05Count,
      maleDisabled: household?.kabMaleAgeGroup05DisabledCount,
    },
    {
      ageGroup: '6 - 11',
      female: household?.kabFemaleAgeGroup611Count,
      femaleDisabled: household?.kabFemaleAgeGroup611DisabledCount,
      male: household?.kabMaleAgeGroup611Count,
      maleDisabled: household?.kabMaleAgeGroup611DisabledCount,
    },
    {
      ageGroup: '12 - 17',
      female: household?.kabFemaleAgeGroup1217Count,
      femaleDisabled: household?.kabFemaleAgeGroup1217DisabledCount,
      male: household?.kabMaleAgeGroup1217Count,
      maleDisabled: household?.kabMaleAgeGroup1217DisabledCount,
    },
    {
      ageGroup: '18 - 59',
      female: household?.kabFemaleAgeGroup1859Count,
      femaleDisabled: household?.kabFemaleAgeGroup1859DisabledCount,
      pregnant: household?.kabPregnantCount,
      male: household?.kabMaleAgeGroup1859Count,
      maleDisabled: household?.kabMaleAgeGroup1859DisabledCount,
    },
    {
      ageGroup: '60 +',
      female: household?.kabFemaleAgeGroup60Count,
      femaleDisabled: household?.kabFemaleAgeGroup60DisabledCount,
      male: household?.kabMaleAgeGroup60Count,
      maleDisabled: household?.kabMaleAgeGroup60DisabledCount,
    },
  ];
  const footer = [
    {
      label: t('Other'),
      value: household?.kabOtherSexGroupCount,
      dataCy: 'kab-other',
    },
    {
      label: t('Unknown'),
      value: household?.kabUnknownSexGroupCount,
      dataCy: 'kab-unknown',
    },
    { label: t('Size'), value: household?.kabSize, dataCy: 'kab-size' },
  ];
  return (
    <OverviewPaper
      data-cy="known-affected-beneficiaries"
      sx={{ padding: responsiveValue('16px', '20px 44px') }}
    >
      <Title>
        <Box sx={{ display: 'flex', alignItems: 'center' }}>
          <Typography variant="h6" data-cy="kab-title">
            {title}
          </Typography>
          <Tooltip
            title={t(
              `Figures represent ${beneficiaryGroup?.memberLabelPlural} reported by data subjects counted from ${beneficiaryGroup?.memberLabel} records, not declared ${beneficiaryGroup?.groupLabel} size.`,
            )}
          >
            <IconButton color="primary" aria-label={title} data-cy="kab-info">
              <Info />
            </IconButton>
          </Tooltip>
        </Box>
      </Title>
      <TableContainer>
        <Table>
          <TableHead>
            <TableRow>
              <TableCell align="left">{t('Age Group')}</TableCell>
              <GreyTableCell align="left">{t('Females')}</GreyTableCell>
              <GreyTableCell align="left">{t('with disability')}</GreyTableCell>
              <GreyTableCell align="left">{t('Pregnant')}</GreyTableCell>
              <TableCell align="left" />
              <GreyTableCell align="left">{t('Males')}</GreyTableCell>
              <GreyTableCell align="left">{t('with disability')}</GreyTableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.ageGroup} data-cy={row.dataCy}>
                <TableCell align="left">{row.ageGroup}</TableCell>
                <GreyTableCell align="left">{format(row.female)}</GreyTableCell>
                <GreyTableCell align="left">
                  {format(row.femaleDisabled)}
                </GreyTableCell>
                <GreyTableCell align="left">
                  {format(row.pregnant)}
                </GreyTableCell>
                <TableCell align="left" />
                <GreyTableCell align="left">{format(row.male)}</GreyTableCell>
                <GreyTableCell align="left">
                  {format(row.maleDisabled)}
                </GreyTableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      <Box
        sx={{
          display: 'flex',
          flexWrap: 'wrap',
          mt: 2,
        }}
      >
        {footer.map((field) => (
          <Box key={field.label} sx={{ mr: 2 }} data-cy={field.dataCy}>
            <LabelizedField label={field.label} value={format(field.value)} />
          </Box>
        ))}
      </Box>
    </OverviewPaper>
  );
}
