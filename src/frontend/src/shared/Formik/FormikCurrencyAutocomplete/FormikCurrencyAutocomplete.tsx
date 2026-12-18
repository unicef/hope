import { TextField, Autocomplete } from '@mui/material';
import { useTranslation } from 'react-i18next';
import get from 'lodash/get';
import type { ReactElement } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import type { CurrencyChoice } from '@restgenerated/models/CurrencyChoice';

export const getCurrencyLabel = (option: CurrencyChoice): string => {
  if (option.visionCode && option.visionCode !== option.value) {
    return `${option.name} (${option.value} / Vision: ${option.visionCode})`;
  }
  return option.name;
};

export const FormikCurrencyAutocomplete = ({
  field,
  form,
  disabled,
  ...otherProps
}): ReactElement => {
  const { t } = useTranslation();

  const { data } = useQuery({
    queryKey: restQueryKey(RestService.restChoicesCurrenciesList),
    queryFn: () => RestService.restChoicesCurrenciesList(),
  });

  const handleChange = (_e, option: CurrencyChoice | null): void => {
    if (!option) {
      form.setFieldValue(field.name, null);
    } else {
      form.setFieldValue(field.name, option.value);
    }
  };

  const isInvalid =
    get(form.errors, field.name) &&
    (get(form.touched, field.name) || form.submitCount > 0);

  if (!data) return null;
  return (
    <Autocomplete<CurrencyChoice>
      options={data || []}
      defaultValue={field.value}
      getOptionLabel={getCurrencyLabel}
      onChange={handleChange}
      disabled={disabled}
      fullWidth
      renderInput={(params) => (
        <TextField
          {...params}
          label={t('Currency')}
          variant="outlined"
          size="small"
          error={isInvalid}
          helperText={`${isInvalid ? get(form.errors, field.name) : ''}`}
          slotProps={{
            ...params.slotProps,
            formHelperText: {
              'data-cy': `helper-text-${field.name}`,
            } as Record<string, string>,
          }}
          {...otherProps}
        />
      )}
      data-cy="input-currency"
    />
  );
};
