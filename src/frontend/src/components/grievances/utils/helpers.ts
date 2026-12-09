export const handleSelected = (
  item,
  arrayName,
  arrayOfValues,
  setFieldValue,
): void => {
  const newSelected = [...arrayOfValues];
  const selectedIndex = newSelected.indexOf(item);
  if (selectedIndex !== -1) {
    newSelected.splice(selectedIndex, 1);
  } else {
    newSelected.push(item);
  }
  setFieldValue(arrayName, newSelected);
};

export const removeItemById = (array, id: string, arrayHelpers): void => {
  const index = array?.findIndex((item) => item.id === id);
  if (index !== -1) {
    arrayHelpers.remove(index);
  }
};

export const getIndexForId = (array, id?: string): number => {
  if (!id) {
    return -1;
  }

  const index = array.findIndex((item) => item.id === id);
  return index !== -1 ? index : 0;
};

const PEOPLE_UPDATE_HOUSEHOLD_FIELDS = [
  'admin1',
  'admin2',
  'admin3',
  'admin4',
  'zip_code',
  'facility',
  'facility_admin_area',
];

export const isPeopleUpdateHouseholdField = (fieldName?: string): boolean =>
  PEOPLE_UPDATE_HOUSEHOLD_FIELDS.includes(fieldName || '');

export const getSelectOneDisplayValue = (
  value,
  choices?: Array<{ value: any; labelEn?: string }>,
): string => {
  const label =
    value && typeof value === 'object' && 'name' in value
      ? value.name
      : choices?.find((choice) => choice.value === value)?.labelEn;
  return (
    label || (!choices?.length && typeof value === 'string' && value) || '-'
  );
};

export const removeIdPropertyFromObjects = (objects) =>
  objects?.map((obj) => {
    const rest = { ...obj };
    delete rest.id;
    return rest;
  });
