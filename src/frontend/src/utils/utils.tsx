import type { HeadCell } from '@core/Table/EnhancedTableHead';
import { Box, Typography } from '@mui/material';
import { PaymentPlanBackgroundActionStatusEnum } from '@restgenerated/models/PaymentPlanBackgroundActionStatusEnum';
import { BuildStatusEnum } from '@restgenerated/models/BuildStatusEnum';
import { PaymentPlanStatusEnum as PaymentPlanStatus } from '@restgenerated/models/PaymentPlanStatusEnum';
import { PaymentStatusEnum } from '@restgenerated/models/PaymentStatusEnum';
import { PaymentVerificationStatusEnum } from '@restgenerated/models/PaymentVerificationStatusEnum';
import { PaymentVerificationSummaryStatusEnum } from '@restgenerated/models/PaymentVerificationSummaryStatusEnum';
import { ProfileStatusEnum } from '@restgenerated/models/ProfileStatusEnum';
import { ProgramStatusEnum } from '@restgenerated/models/ProgramStatusEnum';
import { RegistrationDataImportStatusEnum } from '@restgenerated/models/RegistrationDataImportStatusEnum';
import _, { camelCase, startCase } from 'lodash';
import moment from 'moment';
import type { ReactElement } from 'react';
import type { useLocation, useNavigate } from 'react-router-dom';
import type { theme as themeObj } from '../theme';
import { GRIEVANCE_CATEGORIES, PAYMENT_PLAN_STATES } from './constants';

export function displayNameWithLatin(
  obj: Record<string, any> | null | undefined,
  key: string,
): string | ReactElement | null {
  if (!obj) return null;
  const name = obj[key];
  if (!name) return null;
  const latinName = obj[`${key}Latin`];
  if (!latinName) return name;
  return (
    <Box
      component="span"
      sx={{ display: 'inline-flex', flexDirection: 'column', lineHeight: 1.1 }}
    >
      <span>{name}</span>
      <Typography
        variant="caption"
        color="text.secondary"
        sx={{ fontSize: '0.7rem' }}
      >
        {latinName}
      </Typography>
    </Box>
  );
}
const NEWLINE_RE = /[\r\n]/g;

// Formats a string or array value to Normal Case using lodash's startCase
export function formatNormalCaseValue(value: string | string[]): string {
  if (typeof value === 'string') {
    return startCase(value);
  }
  return String(value);
}
export function safeStringify(value) {
  if (typeof value === 'object' && value !== null) {
    try {
      return JSON.stringify(value);
    } catch {
      return '[object Object]';
    }
  }
  return String(value);
}
// Status color for periodic data updates online edits
// TODO: replace with generated enum once backend exposes these as a typed enum
export function periodicDataUpdatesOnlineEditsStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case 'NEW':
      return theme.hctPalette.gray;
    case 'READY':
      return theme.hctPalette.orange;
    case 'APPROVED':
      return theme.hctPalette.green;
    case 'MERGED':
      return theme.hctPalette.darkerBlue;
    case 'MERGING':
      return theme.hctPalette.blue;
    case 'CREATING':
      return theme.hctPalette.blue;
    case 'FAILED_MERGE':
      return theme.hctPalette.red;
    case 'FAILED_CREATE':
      return theme.hctPalette.red;
    default:
      return theme.hctPalette.gray;
  }
}

const Gender = new Map([
  ['MALE', 'Male'],
  ['FEMALE', 'Female'],
  ['OTHER', 'Other'],
  ['NOT_COLLECTED', 'Not Collected'],
  ['NOT_ANSWERED', 'Not Answered'],
]);

export const sexToCapitalize = (sex: string): string => {
  if (Gender.has(sex)) {
    return Gender.get(sex);
  }
  return sex;
};

export function opacityToHex(opacity: number): string {
  return Math.floor(opacity * 0xff).toString(16);
}

export const isPartnerVisible = (partnerName: string): boolean => {
  if (!partnerName) return false;
  return (
    !partnerName.startsWith('UNICEF Partner for') && partnerName !== 'UNICEF HQ'
  );
};

export function mapPartnerChoicesFromChoicesWithoutUnicef(
  choices,
  selectedPartners,
) {
  return choices
    .filter((partner) => isPartnerVisible(partner.name))
    .map((partner) => ({
      value: partner.value,
      label: partner.name,
      disabled: selectedPartners.some((p) => p.id === partner.value),
    }));
}

export function mapPartnerChoicesFromProgramWithoutUnicef(
  choices,
  selectedPartners,
) {
  return choices
    .filter((partner) => isPartnerVisible(partner.name))
    .map((partner) => ({
      value: partner.id,
      label: partner.name,
      disabled: selectedPartners.some((p) => p.id === partner.value),
    }));
}

export function programStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case ProgramStatusEnum.DRAFT:
      return theme.hctPalette.gray;
    case ProgramStatusEnum.ACTIVE:
      return theme.hctPalette.green;
    case ProgramStatusEnum.FINISHED:
      return theme.hctPalette.gray;
    default:
      return theme.hctPalette.orange;
  }
}

export function populationStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case ProgramStatusEnum.ACTIVE:
      return theme.hctPalette.green;
    default:
      return theme.hctPalette.gray;
  }
}

export function paymentStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case PaymentStatusEnum.PENDING:
    case PaymentStatusEnum.SENT_TO_PAYMENT_GATEWAY:
    case PaymentStatusEnum.SENT_TO_FSP:
      return theme.hctPalette.orange;
    case PaymentStatusEnum.DISTRIBUTION_SUCCESSFUL:
    case PaymentStatusEnum.TRANSACTION_SUCCESSFUL:
      return theme.hctPalette.green;
    case PaymentStatusEnum.PARTIALLY_DISTRIBUTED:
      return theme.hctPalette.lightBlue;
    default:
      return theme.palette.error.main;
  }
}

export function paymentStatusDisplayMap(status: string): string {
  switch (status) {
    case PaymentStatusEnum.PENDING:
      return 'PENDING';
    case PaymentStatusEnum.NOT_ELIGIBLE:
      return 'NOT ELIGIBLE';
    case PaymentStatusEnum.DISTRIBUTION_SUCCESSFUL:
    case PaymentStatusEnum.TRANSACTION_SUCCESSFUL:
      return 'DELIVERED FULLY';
    case PaymentStatusEnum.PARTIALLY_DISTRIBUTED:
      return 'DELIVERED PARTIALLY';
    case PaymentStatusEnum.NOT_DISTRIBUTED:
      return 'NOT DELIVERED';
    case PaymentStatusEnum.FORCE_FAILED:
      return 'FORCE FAILED';
    case PaymentStatusEnum.MANUALLY_CANCELLED:
      return 'MANUALLY CANCELLED';
    case PaymentStatusEnum.SENT_TO_PAYMENT_GATEWAY:
      return 'SENT TO PAYMENT GATEWAY';
    case PaymentStatusEnum.SENT_TO_FSP:
      return 'SENT TO FSP';
    default:
      return 'UNSUCCESSFUL';
  }
}

export function targetPopulationStatusDisplayMap(status: string): string {
  switch (status) {
    case PaymentPlanStatus.OPEN:
      return 'OPEN';
    case PaymentPlanStatus.LOCKED:
      return 'LOCKED';
    case PaymentPlanStatus.TP_OPEN:
      return 'OPEN';
    case PaymentPlanStatus.DRAFT:
      return 'READY FOR PAYMENT MODULE';
    case PaymentPlanStatus.TP_LOCKED:
      return 'LOCKED';
    case PaymentPlanStatus.STEFICON_WAIT:
      return 'STEFICON WAIT';
    case PaymentPlanStatus.STEFICON_RUN:
      return 'STEFICON RUN';
    case PaymentPlanStatus.STEFICON_ERROR:
      return 'STEFICON ERROR';
    case PaymentPlanStatus.STEFICON_COMPLETED:
      return 'STEFICON COMPLETED';

    //   if other PP statuses ==> ASSIGNED
    default:
      return 'ASSIGNED';
  }
}

export function paymentVerificationStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case PaymentVerificationSummaryStatusEnum.ACTIVE:
      return theme.hctPalette.green;
    case PaymentVerificationSummaryStatusEnum.PENDING:
      return theme.hctPalette.orange;
    case PaymentVerificationSummaryStatusEnum.FINISHED:
      return theme.hctPalette.gray;
    default:
      return theme.palette.error.main;
  }
}

export function verificationRecordsStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case PaymentVerificationStatusEnum.PENDING:
      return theme.hctPalette.gray;
    case PaymentVerificationStatusEnum.RECEIVED:
      return theme.hctPalette.green;
    case PaymentVerificationStatusEnum.NOT_RECEIVED:
      return theme.palette.error.main;
    case PaymentVerificationStatusEnum.RECEIVED_WITH_ISSUES:
      return theme.hctPalette.orange;
    default:
      return theme.palette.error.main;
  }
}

export function registrationDataImportStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case RegistrationDataImportStatusEnum.MERGED:
      return theme.hctPalette.green;
    case RegistrationDataImportStatusEnum.IMPORT_ERROR:
    case RegistrationDataImportStatusEnum.MERGE_ERROR:
    case RegistrationDataImportStatusEnum.DEDUPLICATION_FAILED:
      return theme.palette.error.main;
    default:
      return theme.hctPalette.orange;
  }
}

export function paymentPlanStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  const colorsMap = {
    ['ASSIGNED']: theme.hctPalette.gray,
    [PaymentPlanStatus.ACCEPTED]: theme.hctPalette.green,
    [PaymentPlanStatus.DRAFT]: theme.hctPalette.lighterGray,
    [PaymentPlanStatus.FINISHED]: theme.hctPalette.green,
    [PaymentPlanStatus.IN_APPROVAL]: theme.hctPalette.blue,
    [PaymentPlanStatus.IN_AUTHORIZATION]: theme.hctPalette.blue,
    [PaymentPlanStatus.IN_REVIEW]: theme.hctPalette.blue,
    [PaymentPlanStatus.LOCKED]: theme.hctPalette.gray,
    [PaymentPlanStatus.LOCKED_FSP]: theme.hctPalette.gray,
    [PaymentPlanStatus.OPEN]: theme.hctPalette.lighterGray,
    [PaymentPlanStatus.STEFICON_COMPLETED]: theme.hctPalette.green,
    [PaymentPlanStatus.STEFICON_ERROR]: theme.palette.error.main,
    [PaymentPlanStatus.STEFICON_RUN]: theme.hctPalette.blue,
    [PaymentPlanStatus.STEFICON_WAIT]: theme.hctPalette.orange,
    [PaymentPlanStatus.TP_LOCKED]: theme.hctPalette.gray,
    [PaymentPlanStatus.TP_OPEN]: theme.hctPalette.lighterGray,
    [PaymentPlanStatus.ABORTED]: theme.hctPalette.red,
    [PaymentPlanStatus.READY_FOR_CLOSURE]: theme.hctPalette.teal,
    [PaymentPlanStatus.CLOSED]: theme.hctPalette.blue,
  };
  if (status in colorsMap) {
    return colorsMap[status];
  }
  return theme.hctPalette.gray;
}

export function paymentPlanBuildStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  const colorsMap = {
    [BuildStatusEnum.OK]: theme.hctPalette.green,
    [BuildStatusEnum.FAILED]: theme.hctPalette.red,
    [BuildStatusEnum.BUILDING]: theme.hctPalette.orange,
    [BuildStatusEnum.PENDING]: theme.hctPalette.gray,
  };
  if (status in colorsMap) {
    return colorsMap[status];
  }
  return theme.palette.error.main;
}

export function periodicDataUpdateTemplateStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  // TODO: replace with generated enum once backend exposes these as a typed enum
  const colorsMap = {
    NEW: theme.hctPalette.gray,
    EXPORTED: theme.hctPalette.green,
    FAILED: theme.hctPalette.red,
    TO_EXPORT: theme.hctPalette.gray,
    ['NOT_SCHEDULED']: theme.hctPalette.gray,
    ['CANCELED']: theme.hctPalette.gray,
    EXPORTING: theme.hctPalette.orange,
  };
  if (status in colorsMap) {
    return colorsMap[status];
  }
  return theme.palette.error.main;
}

export function periodicDataUpdatesUpdatesStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  // TODO: replace with generated enum once backend exposes these as a typed enum
  const colorsMap = {
    SUCCESSFUL: theme.hctPalette.green,
    FAILED: theme.hctPalette.red,
    PENDING: theme.hctPalette.gray,
    ['NOT_SCHEDULED']: theme.hctPalette.gray,
    ['CANCELED']: theme.hctPalette.gray,
    PROCESSING: theme.hctPalette.orange,
  };
  if (status in colorsMap) {
    return colorsMap[status];
  }
  return theme.palette.error.main;
}

export function paymentPlanBackgroundActionStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  const colorsMap = {
    [PaymentPlanBackgroundActionStatusEnum.RULE_ENGINE_RUN]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.RULE_ENGINE_ERROR]:
      theme.palette.error.main,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_EXPORTING]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_EXPORT_ERROR]:
      theme.palette.error.main,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_IMPORTING_ENTITLEMENTS]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_IMPORTING_RECONCILIATION]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_IMPORTING_FSP_EXTRA_FIELDS]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.XLSX_IMPORT_ERROR]:
      theme.palette.error.main,
    [PaymentPlanBackgroundActionStatusEnum.APPLYING_CUSTOM_EXCHANGE_RATE]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.APPLYING_CUSTOM_EXCHANGE_RATE_ERROR]:
      theme.palette.error.main,
    [PaymentPlanBackgroundActionStatusEnum.SEND_TO_PAYMENT_GATEWAY]:
      theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.SEND_TO_PAYMENT_GATEWAY_ERROR]:
      theme.palette.error.main,
    [PaymentPlanBackgroundActionStatusEnum.REBUILDING]: theme.hctPalette.gray,
    [PaymentPlanBackgroundActionStatusEnum.REBUILD_ERROR]:
      theme.palette.error.main,
  };
  if (status in colorsMap) {
    return colorsMap[status];
  }
  return theme.palette.error.main;
}

export function userStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case ProfileStatusEnum.INVITED:
      return theme.hctPalette.gray;
    case ProfileStatusEnum.ACTIVE:
      return theme.hctPalette.green;
    case ProfileStatusEnum.INACTIVE:
      return theme.palette.error.main;
    default:
      return theme.palette.error.main;
  }
}

export function householdStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  // TODO: replace with generated enum once backend exposes HouseholdStatus as a typed enum
  switch (status) {
    case 'ACTIVE':
      return theme.hctPalette.green;
    case 'INACTIVE':
      return theme.palette.error.main;
    default:
      return theme.palette.error.main;
  }
}

export function individualStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  // TODO: replace with generated enum once backend exposes IndividualStatus as a typed enum
  switch (status) {
    case 'ACTIVE':
      return theme.hctPalette.green;
    case 'INACTIVE':
      return theme.palette.error.main;
    default:
      return theme.palette.error.main;
  }
}

export function grievanceTicketStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case 'New':
      return theme.hctPalette.orange;
    case 'Assigned':
      return theme.hctPalette.darkerBlue;
    case 'In Progress':
      return theme.hctPalette.green;
    case 'On Hold':
      return theme.palette.error.main;
    case 'For Approval':
      return theme.hctPalette.darkBrown;
    case 'Closed':
      return theme.hctPalette.gray;
    default:
      return theme.palette.error.main;
  }
}

export function grievanceTicketBadgeColors(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case 'Not urgent':
    case 'Low':
      return theme.hctPalette.green;
    case 'Very urgent':
    case 'High':
      return theme.palette.error.main;
    case 'Urgent':
    case 'Medium':
      return theme.hctPalette.orange;
    default:
      return theme.palette.error.main;
  }
}

export function programCycleStatusToColor(
  theme: typeof themeObj,
  status: string,
): string {
  switch (status) {
    case ProgramStatusEnum.DRAFT:
      return theme.hctPalette.gray;
    case ProgramStatusEnum.ACTIVE:
      return theme.hctPalette.green;
    case ProgramStatusEnum.FINISHED:
      return theme.hctPalette.gray;
    default:
      return theme.hctPalette.gray;
  }
}

export function camelToUnderscore(key): string {
  return key.replace(/([A-Z])/g, '_$1').toLowerCase();
}

export function camelizeArrayObjects(
  arr: Record<string, unknown>[],
): Record<string, unknown>[] {
  if (!Array.isArray(arr)) {
    return arr;
  }

  return arr.map(camelizeObjectKeys);
}

export function camelizeObjectKeys(
  obj: Record<string, unknown>,
): Record<string, unknown> {
  if (!obj) {
    return obj;
  }
  return Object.keys(obj).reduce<Record<string, unknown>>((acc, current) => {
    if (obj[current] == null) {
      acc[camelCase(current)] = obj[current];
    } else if (Array.isArray(obj[current])) {
      acc[camelCase(current)] = camelizeArrayObjects(obj[current]);
    } else if (typeof obj[current] === 'object') {
      acc[camelToUnderscore(current)] = camelizeObjectKeys(
        obj[current] as Record<string, unknown>,
      );
    } else {
      acc[camelCase(current)] = obj[current];
    }
    return acc;
  }, {});
}

export function columnToOrderBy(
  column: string,
  orderDirection: string,
): string {
  if (column.startsWith('-')) {
    const clearColumn = column.replace('-', '');
    return camelToUnderscore(
      `${orderDirection === 'asc' ? '-' : ''}${clearColumn}`,
    );
  }
  return camelToUnderscore(`${orderDirection === 'desc' ? '-' : ''}${column}`);
}

export function choicesToDict(choices: Array<Record<string, any>>): {
  [key: string]: string;
} {
  if (!choices) return {};
  return choices.reduce((previousValue, currentValue) => {
    const newDict = { ...previousValue };
    newDict[currentValue.value] = currentValue.name;
    return newDict;
  }, {});
}

export function programStatusToPriority(status: string): number {
  switch (status) {
    case ProgramStatusEnum.DRAFT:
      return 1;
    case ProgramStatusEnum.ACTIVE:
      return 2;
    default:
      return 3;
  }
}

function isBase64(str) {
  if (typeof str !== 'string') return false;
  if (!str.length || str.length % 4 !== 0) return false;
  // Regex covers pure base64 (no mime or data: prefix)
  return /^[A-Za-z0-9+/]+={0,2}$/.test(str);
}

export function decodeIdString(idString: string): string | null {
  if (!idString) {
    return null;
  }
  if (!isBase64(idString)) return idString;
  if (idString.includes(':')) {
    // Already decoded
    return idString.split(':')[1];
  }
  // Check for valid base64 (length multiple of 4, only base64 chars)
  const base64Pattern = /^[A-Za-z0-9+/=]+$/;
  if (idString.length % 4 !== 0 || !base64Pattern.test(idString)) {
    const safeId = idString.replace(NEWLINE_RE, '');
    console.error('decodeIdString: Not a valid base64 string:', safeId);
    return null;
  }
  try {
    const decoded = atob(idString);
    return decoded.split(':')[1];
  } catch (e) {
    const safeId = idString.replace(NEWLINE_RE, '');
    console.error('Failed to decode string:', e, safeId);
    return null;
  }
}

export function formatCurrency(
  amount: number,
  onlyNumberValue = false,
): string {
  // If amount is null or undefined, return '-'
  if (amount === null || amount === undefined) {
    return '-';
  }

  // Use formatFigure for consistent formatting with 2 decimal places
  const formatted = formatFigure(amount, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  // If formatFigure returns '-' (for NaN or invalid values), return it as-is
  if (formatted === '-') {
    return '-';
  }

  return `${formatted}${onlyNumberValue ? '' : ' USD'}`;
}

/**
 * A redenomination leaves two Currency rows sharing one ISO `code`, so `visionCode` is
 * appended in brackets when it differs, matching how the backend renders a Currency.
 */
function currencyVariantSuffix(
  currency: string,
  visionCode?: string | null,
): string {
  return visionCode && visionCode !== currency ? ` (${visionCode})` : '';
}

export function formatCurrencyCode(
  currency?: string | null,
  visionCode?: string | null,
): string | null {
  if (!currency) return null;
  return `${currency}${currencyVariantSuffix(currency, visionCode)}`;
}

export function formatCurrencyWithSymbol(
  amount: number | string | null | undefined,
  currency = 'USD',
  visionCode?: string | null,
): string {
  // If amount is null or undefined just show '-'
  if (amount === null || amount === undefined) {
    return '-';
  }
  // Handle 0 as a valid value
  const amountCleared = amount === 0 ? 0 : amount || 0;

  // Convert to number for processing
  const numValue =
    typeof amountCleared === 'string'
      ? parseFloat(amountCleared)
      : amountCleared;

  // If parsing failed or value is NaN, return '-'
  if (isNaN(numValue)) {
    return '-';
  }

  // if currency is unknown, simply format using most common formatting option, and don't show currency symbol
  if (!currency) return formatCurrency(numValue, true);

  const suffix = currencyVariantSuffix(currency, visionCode);

  // Guard against non-ISO-4217 currency codes (e.g. app-specific codes like SYP01)
  // Intl.NumberFormat only accepts valid 3-letter ISO 4217 codes
  const ISO_CURRENCY_RE = /^[A-Z]{3}$/;
  if (currency === 'USDC' || !ISO_CURRENCY_RE.test(currency)) {
    return `${formatFigure(numValue)} ${currency}${suffix}`;
  }

  // undefined forces to use local browser settings
  const formattedAmount = new Intl.NumberFormat(undefined, {
    style: 'currency',
    currency,
    // enable this if decided that we always want code and not a symbol
    currencyDisplay: 'code',
  }).format(numValue);

  return `${formattedAmount}${suffix}`;
}

export function countPercentage(
  partialValue: number,
  totalValue: number,
): number {
  if (!totalValue || !partialValue) return 0;
  return +((partialValue / totalValue) * 100).toFixed(2);
}

export function getPercentage(
  partialValue: number,
  totalValue: number,
): string {
  return `${countPercentage(partialValue, totalValue)}%`;
}

export function formatThousands(value: string): string {
  if (!value) return value;
  if (parseInt(value, 10) >= 10000) {
    return `${value.toString().slice(0, -3)}k`;
  }
  return value;
}
export function formatFigure(
  value: number | string | null | undefined,
  options?: {
    minimumFractionDigits?: number;
    maximumFractionDigits?: number;
  },
): string {
  // If value is null or undefined just show '-'
  if (value === null || value === undefined) {
    return '-';
  }

  const numValue = typeof value === 'string' ? parseFloat(value) : value;

  // If parsing failed or value is NaN, return '-'
  if (isNaN(numValue)) {
    return '-';
  }

  const opts = {
    minimumFractionDigits: options?.minimumFractionDigits ?? 0,
    maximumFractionDigits: options?.maximumFractionDigits ?? 2,
  };

  // Use Intl.NumberFormat to format number with proper punctuation (thousands separator and decimal point)
  return new Intl.NumberFormat(undefined, {
    minimumFractionDigits: opts.minimumFractionDigits,
    maximumFractionDigits: opts.maximumFractionDigits,
  }).format(numValue);
}

export function paymentPlanStatusMapping(status): string {
  return PAYMENT_PLAN_STATES[status];
}

export function stableSort(array, comparator) {
  const stabilizedThis = array.map((el, index) => [el, index]);
  stabilizedThis.sort((a, b) => {
    const order = comparator(a[0], b[0]);
    if (order !== 0) return order;
    return a[1] - b[1];
  });
  return stabilizedThis.map((el) => el[0]);
}

export function descendingComparator(a, b, orderBy): number {
  if (b[orderBy] < a[orderBy]) {
    return -1;
  }
  if (b[orderBy] > a[orderBy]) {
    return 1;
  }
  return 0;
}

export function getComparator(
  order,
  orderBy,
): (a: number, b: number) => number {
  return order === 'desc'
    ? (a, b) => descendingComparator(a, b, orderBy)
    : (a, b) => -descendingComparator(a, b, orderBy);
}

export function renderUserName(user): string {
  if (!user) {
    return '-';
  }
  return user?.firstName
    ? `${user?.firstName} ${user?.lastName}`
    : `${user?.email}`;
}

export const getPhoneNoLabel = (
  phoneNo: string,
  phoneNoValid?: boolean,
): string => {
  if (!phoneNo) return '-';
  if (phoneNoValid === false) {
    return 'Invalid Phone Number';
  }
  return phoneNo;
};

const grievanceTypeIssueTypeDict: { [id: string]: boolean | string } = {
  [GRIEVANCE_CATEGORIES.NEGATIVE_FEEDBACK]: false,
  [GRIEVANCE_CATEGORIES.POSITIVE_FEEDBACK]: false,
  [GRIEVANCE_CATEGORIES.REFERRAL]: false,
  [GRIEVANCE_CATEGORIES.GRIEVANCE_COMPLAINT]: false,
  [GRIEVANCE_CATEGORIES.SENSITIVE_GRIEVANCE]: true,
  [GRIEVANCE_CATEGORIES.DATA_CHANGE]: true,
};

export function thingForSpecificGrievanceType(
  ticket: { category: number | string; issueType?: number | string },
  thingDict,
  defaultThing = null,
  categoryWithIssueTypeDict = grievanceTypeIssueTypeDict,
) {
  const category = ticket.category?.toString();
  const issueType = ticket.issueType?.toString();
  if (!(category in thingDict)) {
    return defaultThing;
  }
  const categoryThing = thingDict[category];
  if (
    categoryWithIssueTypeDict[category] === 'IGNORE' ||
    (!categoryWithIssueTypeDict[category] &&
      (issueType === null || issueType === undefined))
  ) {
    return categoryThing;
  }
  if (!issueType || !(issueType in categoryThing)) {
    return defaultThing;
  }
  return categoryThing[issueType ?? ''];
}

export const isInvalid = (fieldname: string, errors, touched): boolean =>
  errors[fieldname] && touched[fieldname];

export const anon = (inputStr: string, shouldAnonymize: boolean): string => {
  if (!inputStr) return null;
  return shouldAnonymize
    ? inputStr
        .split(' ')
        .map((el) => el.substring(0, 2) + '*'.repeat(3))
        .join(' ')
    : inputStr;
};

export const isPermissionDeniedError = (error): boolean =>
  error?.message.includes('Permission Denied');

export const getFlexFieldTextValue = (_key, value, fieldAttribute): string => {
  let textValue = value;
  if (!fieldAttribute) return textValue;
  if (fieldAttribute.type === 'SELECT_ONE') {
    textValue =
      fieldAttribute.choices.find((item) => item.value === value)?.labelEn ||
      value;
  }
  if (fieldAttribute.type === 'SELECT_MANY') {
    const values = fieldAttribute.choices.filter((item) =>
      value.includes(item.value),
    );
    textValue = values.map((item) => item.labelEn).join(', ');
  }

  return textValue;
};

export function renderSomethingOrDash(something): number | string | boolean {
  if (something === null || something === undefined) {
    return '-';
  }
  return something;
}

export function renderBoolean(booleanValue: boolean): string {
  if (booleanValue === null || booleanValue === undefined) {
    return '-';
  }
  switch (booleanValue) {
    case true:
      return 'Yes';
    default:
      return 'No';
  }
}

export const formatAge = (age): string | number => {
  if (age > 0) {
    return age;
  }
  return '<1';
};

export const round = (value: number, decimals = 2): number =>
  Math.round((value + Number.EPSILON) * 10 ** decimals) / 10 ** decimals;

type Location = ReturnType<typeof useLocation>;
export type FilterValue = string | string[] | boolean | null | undefined;
export type Filter = { [key: string]: FilterValue };

export const getFilterFromQueryParams = (
  location: Location,
  initialFilter: Filter = {},
): Filter => {
  const filter: Filter = { ...initialFilter };

  try {
    const searchParams = new URLSearchParams(location.search);

    for (const [key, value] of searchParams.entries()) {
      if (key in filter) {
        const existingValue = filter[key];

        if (Array.isArray(existingValue)) {
          const values = value.split(',');
          filter[key] = [...existingValue, ...values];
        } else {
          filter[key] =
            value !== 'true' && value !== 'false' ? value : value === 'true';
        }
      }
    }
  } catch (error) {
    console.error('Error parsing query parameters:', error);
    return { ...initialFilter };
  }

  return filter;
};

type HandleFilterChange = (key: string, value: FilterValue) => void;
type HandleApplyFilterChanges = () => void;
type HandleClearFilter = () => void;

interface HandleFilterChangeFunctions {
  handleFilterChange: HandleFilterChange;
  applyFilterChanges: HandleApplyFilterChanges;
  clearFilter: HandleClearFilter;
}

export const MIN_PHONE_SEARCH_DIGITS = 4;

export const isPhoneSearchTooShort = (phone?: string | null): boolean =>
  !!phone && phone.replace(/\D/g, '').length < MIN_PHONE_SEARCH_DIGITS;

// Filter state can be seeded straight from the URL, which bypasses the apply-time
// guard in the filter components. The backend rejects a short phone with a 400, so
// drop it here rather than firing a request that cannot succeed.
export const sanitizePhoneSearch = (phone?: string | null): string => {
  const trimmed = phone?.trim() ?? '';
  return isPhoneSearchTooShort(trimmed) ? '' : trimmed;
};

export const createHandleApplyFilterChange = (
  initialFilter: Filter,
  navigate: ReturnType<typeof useNavigate>,
  location: Location,
  filter: Filter,
  setFilter: (filter: { [key: string]: FilterValue }) => void,
  appliedFilter: Filter,
  setAppliedFilter: (filter: Filter) => void,
): HandleFilterChangeFunctions => {
  const handleFilterChange = (key: string, value: FilterValue): void => {
    const newFilter = {
      ...filter,
      [key]: value,
    };

    setFilter(newFilter);
  };

  const applyFilterChanges = (): void => {
    setAppliedFilter(filter);

    const params = new URLSearchParams(location.search);
    Object.entries(filter).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') {
        if (Array.isArray(value)) {
          params.delete(key);
          value.forEach((val) => {
            if (val !== null && val !== undefined) {
              params.append(key, val);
            }
          });
        } else {
          const paramValue =
            typeof value === 'boolean' ? value.toString() : value;
          params.set(key, paramValue);
        }
      } else {
        params.delete(key);
      }
    });

    const search = params.toString();
    navigate({ search });

    setFilter(filter);
  };

  const clearFilter = (): void => {
    const params = new URLSearchParams(location.search);
    Object.keys(appliedFilter).forEach((key) => {
      params.delete(key);
    });
    const search = params.toString();
    navigate({ search });
    setFilter(initialFilter);
    setAppliedFilter(initialFilter);
  };

  return {
    handleFilterChange,
    applyFilterChanges,
    clearFilter,
  };
};

export const tomorrow = new Date().setDate(new Date().getDate() + 1);
export const today = new Date();
today.setHours(0, 0, 0, 0);

type DateType = 'startOfDay' | 'endOfDay';

export const dateToIsoString = (date: Date, type: DateType): string => {
  if (!date) return null;
  if (type === 'startOfDay') {
    return moment(date).startOf('day').toISOString();
  }
  if (type === 'endOfDay') {
    return moment(date).endOf('day').toISOString();
  }
  throw new Error('Invalid type specified');
};

// autocompletes utils
export const handleAutocompleteChange = (
  name,
  value,
  handleFilterChange,
): void => {
  if (value === null || value === undefined) {
    handleFilterChange(name, '');
  }
  if (value) {
    handleFilterChange(name, value);
  }
};

export const handleOptionSelected = (
  option: string | undefined,
  value: string | null | undefined,
): boolean => {
  if (!value) {
    return !option;
  }
  return option === value;
};

export function adjustHeadCells<T>(
  headCells: HeadCell<T>[],
  beneficiaryGroup: any | undefined,
  replacements: {
    [key: string]: (beneficiaryGroup) => string;
  },
) {
  if (!beneficiaryGroup) return headCells;
  return headCells.map((cell) => {
    // @ts-ignore
    if (replacements[cell.id]) {
      // @ts-ignore
      return { ...cell, label: replacements[cell.id](beneficiaryGroup) };
    }
    return cell;
  });
}

export const filterEmptyParams = (params) => {
  if (!params) return {};

  return Object.fromEntries(
    Object.entries(params).filter(([, value]) => {
      // Handle basic empty values
      if (
        value === undefined ||
        value === null ||
        value === '' ||
        (Array.isArray(value) && value.length === 1 && value[0] === '')
      ) {
        return false;
      }

      // Handle empty arrays
      if (Array.isArray(value) && value.length === 0) {
        return false;
      }

      // Handle JSON strings that represent empty objects or objects with empty values
      if (
        typeof value === 'string' &&
        (value.startsWith('{') || value.startsWith('['))
      ) {
        try {
          const parsedValue = JSON.parse(value);

          // Empty arrays in JSON format
          if (Array.isArray(parsedValue) && parsedValue.length === 0) {
            return false;
          }

          // Objects with empty values
          if (typeof parsedValue === 'object' && parsedValue !== null) {
            const hasNonEmptyValue = Object.values(parsedValue).some(
              (v) => v !== '' && v !== null && v !== undefined,
            );
            return hasNonEmptyValue;
          }
        } catch {
          // If parsing fails, keep the value
          return true;
        }
      }

      return true;
    }),
  );
};

export function deepCamelize(data) {
  const notCamelizedKeys = ['form_errors', 'household_data'];

  if (_.isArray(data)) {
    return data.map(deepCamelize);
  } else if (_.isObject(data)) {
    return _.reduce(
      data,
      (result, value, key) => {
        const camelKey = _.camelCase(key);

        if (notCamelizedKeys.includes(key)) {
          // Special handling for error_info to keep it as is
          result[camelKey] = value;
          return result;
        }
        if (key.endsWith('_i_f') || key.endsWith('_h_f')) {
          result[key] = deepCamelize(value);
          return result;
        }

        result[camelKey] = deepCamelize(value);
        return result;
      },
      {},
    );
  }
  return data;
}

export function deepUnderscore(data) {
  const notUnderscoreKeys = [];
  if (_.isArray(data)) {
    return data.map(deepUnderscore);
  } else if (_.isObject(data)) {
    return _.reduce(
      data,
      (result, value, key) => {
        // Special handling for keys that follow the pattern of letters followed by numbers
        if (notUnderscoreKeys.includes(key)) {
          result[_.snakeCase(key)] = value;
        } else if (/^[a-zA-Z]+\d+$/.test(key)) {
          // Keep original key for letter+number pattern fields
          result[key] = deepUnderscore(value);
        } else {
          // Normal snake_case conversion for other fields
          const underscoreKey = _.snakeCase(key);
          result[underscoreKey] = deepUnderscore(value);
        }
        return result;
      },
      {},
    );
  }
  return data;
}

export const fieldNameToLabel = (fieldName: string): string => {
  if (!fieldName) return '';

  return fieldName
    .split('_')
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
    .join(' ');
};

export interface ApiErrorShape {
  body?: unknown;
  message?: unknown;
}

export function showApiErrorMessages(
  error: ApiErrorShape,
  showMessage: (msg: string) => void,
  fallbackMsg: string = 'An error occurred',
): void {
  // Helper to convert field names to readable labels and remove array indexes
  function formatFieldLabel(field: string): string {
    let cleaned = field.replace(/\[\d+\]/g, '');
    cleaned = cleaned.split('.').pop();
    if (cleaned === 'detail') return '';
    if (_.snakeCase(cleaned) === 'beneficiary_group') return 'Payee Label';
    let label = cleaned.replace(/_/g, ' ');
    label = label.replace(/([a-z])([A-Z])/g, '$1 $2');
    label = label
      .split(' ')
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
      .join(' ');
    return label.trim();
  }

  // Collect errors per field
  function collectErrors(
    obj: unknown,
    path: string = '',
    errors: Record<string, string[]> = {},
  ) {
    if (Array.isArray(obj)) {
      obj.forEach((item) => {
        collectErrors(item, path, errors);
      });
    } else if (obj && typeof obj === 'object') {
      Object.entries(obj).forEach(([key, value]) => {
        const newPath = path ? `${path}.${key}` : key;
        collectErrors(value, newPath, errors);
      });
    } else if (typeof obj === 'string') {
      const label = path ? formatFieldLabel(path) : '';
      if (!errors[label]) errors[label] = [];
      errors[label].push(obj);
    }
    return errors;
  }

  const messages: string[] = [];

  // Helper to show message or fallback if empty
  function showOrFallback(msg: string) {
    const out = (msg || '').toString().trim();
    if (out) showMessage(out);
    else showMessage(fallbackMsg);
  }

  // Handle plain array of strings (e.g. ["msg1", "msg2"])
  if (Array.isArray(error) && error.every((item) => typeof item === 'string')) {
    showOrFallback(error.join('  \n'));
    return;
  }

  // Handle array of errors in error.body
  if (error && typeof error === 'object' && Array.isArray(error.body)) {
    // If error.body is a plain array of strings
    if (error.body.every((item) => typeof item === 'string')) {
      showOrFallback(error.body.join('  \n'));
      return;
    }
    const errors = collectErrors(error.body);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    showOrFallback(messages.join('  \n'));
    return;
  }
  // Handle string error in error.body
  if (error && typeof error === 'object' && typeof error.body === 'string') {
    showOrFallback(error.body);
    return;
  }
  // Handle object of arrays/objects in error.body (field errors)
  if (
    error &&
    typeof error === 'object' &&
    typeof error.body === 'object' &&
    error.body !== null
  ) {
    const errors = collectErrors(error.body);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    showOrFallback(messages.join('  \n'));
    return;
  }
  // Handle top-level object of arrays (field errors)
  if (error && typeof error === 'object' && error !== null) {
    const errors = collectErrors(error);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    showOrFallback(messages.join('  \n'));
    return;
  }
  // Handle string error in error.message
  if (error && typeof error === 'object' && typeof error.message === 'string') {
    showOrFallback(error.message);
    return;
  }
  showOrFallback(fallbackMsg);
}

export function getApiErrorMessages(
  error: ApiErrorShape,
  fallbackMsg: string = 'An error occurred',
): string {
  function formatFieldLabel(field: string): string {
    let cleaned = field.replace(/\[\d+\]/g, '');
    cleaned = cleaned.split('.').pop();
    if (cleaned === 'detail') return '';
    if (_.snakeCase(cleaned) === 'beneficiary_group') return 'Payee Label';
    let label = cleaned.replace(/_/g, ' ');
    label = label.replace(/([a-z])([A-Z])/g, '$1 $2');
    label = label
      .split(' ')
      .map((word) => word.charAt(0).toUpperCase() + word.slice(1).toLowerCase())
      .join(' ');
    return label.trim();
  }

  function collectErrors(
    obj: unknown,
    path: string = '',
    errors: Record<string, string[]> = {},
  ) {
    if (Array.isArray(obj)) {
      obj.forEach((item) => {
        collectErrors(item, path, errors);
      });
    } else if (obj && typeof obj === 'object') {
      Object.entries(obj).forEach(([key, value]) => {
        const newPath = path ? `${path}.${key}` : key;
        collectErrors(value, newPath, errors);
      });
    } else if (typeof obj === 'string') {
      const label = path ? formatFieldLabel(path) : '';
      if (!errors[label]) errors[label] = [];
      errors[label].push(obj);
    }
    return errors;
  }

  const messages: string[] = [];

  if (Array.isArray(error) && error.every((item) => typeof item === 'string')) {
    return error.join('  \n');
  }

  if (error && typeof error === 'object' && Array.isArray(error.body)) {
    if (error.body.every((item) => typeof item === 'string')) {
      return error.body.join('  \n');
    }
    const errors = collectErrors(error.body);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    return messages.join('  \n');
  }
  if (error && typeof error === 'object' && typeof error.body === 'string') {
    return error.body;
  }
  if (
    error &&
    typeof error === 'object' &&
    typeof error.body === 'object' &&
    error.body !== null
  ) {
    const errors = collectErrors(error.body);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    return messages.join('  \n');
  }
  if (error && typeof error === 'object' && error !== null) {
    const errors = collectErrors(error);
    Object.entries(errors).forEach(([label, msgs]) => {
      msgs.forEach((msg) => {
        messages.push(label ? `${label}: ${msg}` : msg);
      });
    });
    return messages.join('  \n');
  }
  if (error && typeof error === 'object' && typeof error.message === 'string') {
    return error.message;
  }
  return fallbackMsg;
}

// Utility to split camelCase/PascalCase and capitalize
export function splitCamelCase(str: string): string {
  if (!str) return '';
  // Insert space before all caps, then capitalize first letter
  const withSpaces = str
    .replace(/([A-Z])/g, ' $1')
    .replace(/^./, (s) => s.toUpperCase());
  return withSpaces.trim();
}

export const renderNestedObject = (obj: Record<string, any>): string => {
  return Object.entries(obj)
    .map(([k, v]) => {
      if (v && typeof v === 'object' && !Array.isArray(v)) {
        // Handle nested objects - render all properties generically
        const parts = Object.entries(v)
          .map(([key, val]) => {
            let valStr: string;
            if (val === null || val === undefined) {
              valStr = '-';
            } else if (typeof val === 'boolean') {
              valStr = val ? 'true' : 'false';
            } else if (typeof val === 'number') {
              valStr = val.toString();
            } else if (typeof val === 'object') {
              valStr = JSON.stringify(val);
            } else {
              valStr = val as string;
            }
            return `${key}: ${valStr}`;
          })
          .join(', ');
        return `${k}: ${parts}`;
      }
      return `${k}: ${String(v)}`;
    })
    .join('\n');
};
