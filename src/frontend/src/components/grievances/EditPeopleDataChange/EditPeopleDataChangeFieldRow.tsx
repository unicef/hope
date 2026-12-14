import { Grid, IconButton } from '@mui/material';
import camelCase from 'lodash/camelCase';
import { Delete } from '@mui/icons-material';
import { useLocation } from 'react-router-dom';
import { useField, Field } from 'formik';
import type { ReactElement } from 'react';
import { useEffect } from 'react';
import { FormikSelectField } from '@shared/Formik/FormikSelectField';
import { EditPeopleDataChangeField } from './EditPeopleDataChangeField';
import { CurrentValue } from './CurrentValue';
import type { IndividualDetail } from '@restgenerated/models/IndividualDetail';
import {
  ResponsiveGrid,
  ResponsiveGridContainer,
  responsiveValue,
} from 'src/responsive';
import { isPeopleUpdateHouseholdField } from '../utils/helpers';

export interface EditPeopleDataChangeFieldRowProps {
  fields: any[];
  individual: IndividualDetail;
  itemValue: { fieldName: string; fieldValue: string | number | Date };
  index: number;
  notAvailableFields: string[];
  onDelete: () => void;
  values;
}
export const EditPeopleDataChangeFieldRow = ({
  fields,
  individual,
  index,
  itemValue,
  notAvailableFields,
  onDelete,
  values,
}: EditPeopleDataChangeFieldRowProps): ReactElement => {
  const location = useLocation();
  const isEditTicket = location.pathname.indexOf('edit-ticket') !== -1;
  const field = fields.find((item) => item.name === itemValue.fieldName);
  const isHouseholdField = isPeopleUpdateHouseholdField(itemValue.fieldName);
  const [, , helpers] = useField(
    `individualDataUpdateFields[${index}].isFlexField`,
  );
  useEffect(() => {
    helpers.setValue(field?.isFlexField);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [itemValue.fieldName]);
  return (
    <ResponsiveGridContainer
      spacing={2}
      sx={{
        alignItems: 'center',
        mb: 2,
      }}
    >
      <ResponsiveGrid size="third">
        <Field
          name={`individualDataUpdateFields[${index}].fieldName`}
          fullWidth
          variant="outlined"
          label="Field"
          required
          disabled={isEditTicket}
          component={FormikSelectField}
          choices={fields
            .filter(
              (item) =>
                !notAvailableFields.includes(item.name) ||
                item.name === itemValue?.fieldName,
            )
            .map((item) => ({
              value: item.name,
              name: item.labelEn,
            }))}
        />
      </ResponsiveGrid>
      <ResponsiveGrid size="third">
        <CurrentValue
          field={field}
          value={
            isHouseholdField
              ? individual.household?.[camelCase(itemValue.fieldName)]
              : !field?.isFlexField
                ? individual[camelCase(itemValue.fieldName)]
                : individual.flexFields[itemValue.fieldName]
          }
          values={values}
        />
      </ResponsiveGrid>
      {itemValue.fieldName ? (
        <EditPeopleDataChangeField
          name={`individualDataUpdateFields[${index}].fieldValue`}
          field={field}
        />
      ) : null}
      <Grid
        sx={{ textAlign: responsiveValue('right', 'left') }}
        size={responsiveValue(12, 1)}
      >
        {itemValue.fieldName && (
          <IconButton disabled={isEditTicket} onClick={onDelete}>
            <Delete />
          </IconButton>
        )}
      </Grid>
    </ResponsiveGridContainer>
  );
};
