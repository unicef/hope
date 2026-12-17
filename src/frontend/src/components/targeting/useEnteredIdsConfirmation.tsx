import { useConfirmation } from '@components/core/ConfirmationDialog';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { Box } from '@mui/material';
import type { BeneficiaryGroup } from '@restgenerated/models/BeneficiaryGroup';
import type { TargetPopulationCheckIdsResult } from '@restgenerated/models/TargetPopulationCheckIdsResult';
import { RestService } from '@restgenerated/services/RestService';
import type { TargetingCriteria } from '@utils/targetingUtils';
import type { ReactElement } from 'react';
import { useTranslation } from 'react-i18next';
import { useProgramContext } from 'src/programContext';

interface EnteredIdsSummaryProps {
  result: TargetPopulationCheckIdsResult;
  group?: BeneficiaryGroup;
}

const SummaryLine = ({
  text,
  ids,
}: {
  text: string;
  ids: string[];
}): ReactElement => (
  <Box component="span" sx={{ display: 'block', mb: 2 }}>
    {text}
    <Box
      component="span"
      sx={{
        display: 'block',
        color: 'text.secondary',
        wordBreak: 'break-word',
      }}
    >
      {[...new Set(ids)].join(', ')}
    </Box>
  </Box>
);

const EnteredIdsSummary = ({
  result,
  group,
}: EnteredIdsSummaryProps): ReactElement => {
  const { t } = useTranslation();

  return (
    <>
      {result.duplicate.length > 0 && (
        <SummaryLine
          text={t('{{count}} duplicate ID(s).', {
            count: result.duplicate.length,
          })}
          ids={result.duplicate}
        />
      )}
      {result.invalid.length > 0 && (
        <SummaryLine
          text={t(
            '{{count}} invalid ID(s) that do not exist in this programme.',
            {
              count: result.invalid.length,
            },
          )}
          ids={result.invalid}
        />
      )}
      {result.withdrawn.length > 0 && (
        <SummaryLine
          text={[
            t('{{count}} withdrawn ID(s).', {
              count: result.withdrawn.length,
            }),
            result.withdrawn.some((id) => id.startsWith('IND')) &&
              t(
                'The ID of a withdrawn {{member}} cannot be used to target their {{group}}. If the {{group}} is not withdrawn, it can still be targeted by its {{group}} ID or by the ID of an active {{member}}.',
                { group: group?.groupLabel, member: group?.memberLabel },
              ),
          ]
            .filter(Boolean)
            .join(' ')}
          ids={result.withdrawn}
        />
      )}
      {result.excluded.length > 0 && (
        <SummaryLine
          text={t(
            '{{count}} ID(s) whose {{group}} is listed in Excluded Target Population Entries. These {{groups}} will not be included.',
            {
              count: result.excluded.length,
              group: group?.groupLabel,
              groups: group?.groupLabelPlural,
            },
          )}
          ids={result.excluded}
        />
      )}
      <Box component="span" sx={{ display: 'block' }}>
        {t(
          'The IDs above will not be included in the targeting. {{count}} valid and active ID(s) remain ({{groupCount}} {{groups}}). Other filters and exclusion options still apply. Do you want to proceed?',
          {
            count: result.included.length,
            groupCount: result.includedHouseholds.length,
            groups:
              result.includedHouseholds.length === 1
                ? group?.groupLabel
                : group?.groupLabelPlural,
          },
        )}
      </Box>
    </>
  );
};

export const useEnteredIdsConfirmation = (): ((
  criterias: TargetingCriteria[],
  excludedIds: string,
) => Promise<boolean>) => {
  const { t } = useTranslation();
  const confirm = useConfirmation();
  const { businessAreaSlug, programCode } = useBaseUrl();
  const { selectedProgram } = useProgramContext();

  return async (criterias, excludedIds) => {
    const rules = criterias
      .filter((criteria) => criteria.householdIds || criteria.individualIds)
      .map((criteria) => ({
        householdIds: criteria.householdIds,
        individualIds: criteria.individualIds,
      }));
    if (rules.length === 0) return true;

    const result =
      await RestService.restBusinessAreasProgramsTargetPopulationsCheckIdsCreate(
        {
          businessAreaSlug,
          programCode,
          requestBody: { rules, excludedIds },
        },
      );
    const droppedCount =
      result.duplicate.length +
      result.invalid.length +
      result.withdrawn.length +
      result.excluded.length;
    if (droppedCount === 0) return true;

    try {
      await confirm({
        title: t('Some IDs will not be targeted'),
        content: (
          <EnteredIdsSummary
            result={result}
            group={selectedProgram?.beneficiaryGroup}
          />
        ),
        continueText: t('Proceed'),
        catchOnCancel: true,
      });
      return true;
    } catch {
      return false;
    }
  };
};
