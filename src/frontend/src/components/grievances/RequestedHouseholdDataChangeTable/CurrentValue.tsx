import { GrievanceFlexFieldPhotoModal } from '../GrievancesPhotoModals/GrievanceFlexFieldPhotoModal';
import type { ReactElement } from 'react';
import { getSelectOneDisplayValue } from '../utils/helpers';

export interface CurrentValueProps {
  field: {
    name?: string;
    type?: string;
    choices?: Array<{
      value: any;
      labelEn?: string;
    }>;
  };
  value;
}

export function CurrentValue({
  field,
  value,
}: CurrentValueProps): ReactElement {
  let displayValue;

  if (field?.name === 'country' || field?.name === 'country_origin') {
    displayValue = value || '-';
  } else {
    switch (field?.type) {
      case 'SELECT_ONE':
        displayValue = getSelectOneDisplayValue(value, field.choices);
        break;
      case 'SELECT_MANY':
        if (value instanceof Array) {
          displayValue = value
            .map(
              (choice) =>
                field.choices?.find((item) => item.value === choice)?.labelEn ||
                '-',
            )
            .join(', ');
        } else {
          displayValue = '-';
        }
        break;
      case 'BOOL':
        displayValue = value === null ? '-' : value ? 'Yes' : 'No';
        break;
      case 'IMAGE':
        displayValue = <GrievanceFlexFieldPhotoModal field={field} isCurrent />;
        break;
      default:
        displayValue =
          typeof value === 'object' && value !== null && 'value' in value
            ? value.value
            : typeof value === 'object' && value !== null && 'name' in value
              ? value.name
            : value;
    }
  }
  return (
    <>
      {displayValue === null ||
      displayValue === 'null' ||
      displayValue === undefined ||
      displayValue === ''
        ? '-'
        : displayValue}
    </>
  );
}
