import { Checkbox, TableCell, TableRow } from '@mui/material';
import CheckCircleIcon from '@mui/icons-material/CheckCircle';
import { camelCase, snakeCase } from 'lodash';
import mapKeys from 'lodash/mapKeys';
import styled from 'styled-components';
import { GRIEVANCE_TICKET_STATES } from '@utils/constants';
import { CurrentValue } from './CurrentValue';
import { NewValue } from './NewValue';
import type { ReactElement } from 'react';
import type { HouseholdDetail } from '@restgenerated/models/HouseholdDetail';
import { isAdminLevel } from '../utils/helpers';

const GreenIcon = styled.div`
  color: #28cb15;
`;
const Capitalize = styled.span`
  text-transform: capitalize;
`;

export const householdDataRow = (
  row,
  fieldsDict,
  isSelected,
  index,
  countriesDict,
  ticket,
  isEdit,
  handleSelectBioData,
  household: HouseholdDetail | undefined,
): ReactElement => {
  const fieldName = snakeCase(row[0]);
  const field = fieldsDict[fieldName];

  const isItemSelected = isSelected(fieldName);
  const labelId = `enhanced-table-checkbox-${index}`;
  const valueDetails = mapKeys(row[1], (_v, k) => camelCase(k)) as {
    value: string;
    previousValue: string;
    approveStatus: boolean;
  };

  const previousValue =
    fieldName === 'country' ||
    fieldName === 'country_origin' ||
    fieldName === 'countryOrigin'
      ? countriesDict[valueDetails.previousValue]
      : valueDetails.previousValue;

  const householdValue = field?.isFlexField
    ? household?.flexFields?.[fieldName]
    : household?.[camelCase(fieldName)];

  const currentValue =
    ticket.status === GRIEVANCE_TICKET_STATES.CLOSED
      ? previousValue
      : householdValue;
  return (
    <TableRow role="checkbox" aria-checked={isItemSelected} key={fieldName}>
      <TableCell>
        {isEdit ? (
          <Checkbox
            data-cy="checkbox-household-data"
            onChange={(event) =>
              handleSelectBioData(fieldName, event.target.checked)
            }
            color="primary"
            disabled={ticket.status !== GRIEVANCE_TICKET_STATES.FOR_APPROVAL}
            checked={isItemSelected}
            slotProps={{ input: { 'aria-labelledby': labelId } }}
          />
        ) : (
          isItemSelected && (
            <GreenIcon data-cy="green-tick">
              <CheckCircleIcon />
            </GreenIcon>
          )
        )}
      </TableCell>
      <TableCell id={labelId} scope="row" align="left">
        <Capitalize>
          {isAdminLevel(fieldName)
            ? field?.labelEn
            : snakeCase(row[0]).replaceAll('_h_f', '').replaceAll('_', ' ')}
        </Capitalize>
      </TableCell>
      <TableCell align="left">
        <CurrentValue field={field} value={currentValue} />
      </TableCell>
      <TableCell align="left">
        <NewValue field={field} value={valueDetails.value} />
      </TableCell>
    </TableRow>
  );
};
