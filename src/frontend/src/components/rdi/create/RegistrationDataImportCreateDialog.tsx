import {
  Box,
  Button,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
} from '@mui/material';
import type { SelectChangeEvent } from '@mui/material';
import ExitToAppRoundedIcon from '@mui/icons-material/ExitToAppRounded';
import type { ReactElement } from 'react';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import styled from 'styled-components';
import { Dialog } from '@containers/dialogs/Dialog';
import { DialogActions } from '@containers/dialogs/DialogActions';
import { DialogFooter } from '@containers/dialogs/DialogFooter';
import { DialogTitleWrapper } from '@containers/dialogs/DialogTitleWrapper';
import { usePassFunctionFromChild } from '@hooks/usePassFunctionFromChild';
import { ButtonTooltip } from '@core/ButtonTooltip';
import { useProgramContext } from '../../../programContext';
import { CreateImportFromKoboForm } from './kobo/CreateImportFromKoboForm';
import { CreateImportFromXlsxForm } from './xlsx/CreateImportFromXlsxForm';
import { CreateImportFromProgramPopulationForm } from './programPopulation/CreateImportFromProgramPopulation';
import { PERMISSIONS } from 'src/config/permissions';

const ComboBox = styled(Select)`
  & {
    min-width: 200px;
  }
`;

const StyledInputLabel = styled(InputLabel)`
  background-color: #fff;
`;

const StyledDialogFooter = styled(DialogFooter)`
  && {
    display: flex;
    flex-direction: row;
    flex-wrap: wrap;
    justify-content: space-between;
  }
`;

interface RegistrationDataImportCreateDialogProps {
  rdiImportXlsxDisabled?: boolean;
}

export const RegistrationDataImportCreateDialog = ({
  rdiImportXlsxDisabled,
}: RegistrationDataImportCreateDialogProps): ReactElement => {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [importType, setImportType] = useState('');
  const [submitDisabled, setSubmitDisabled] = useState(true);
  const [submitForm, setSubmitForm] = usePassFunctionFromChild();
  const { isActiveProgram, selectedProgram } = useProgramContext();
  useEffect(() => {
    if (!open) {
      setSubmitDisabled(true);
    }
  }, [open]);

  useEffect(() => {
    if (importType === 'programPopulation') {
      setSubmitDisabled(false);
    }
  }, [importType]);

  const openModalButton = (
    <ButtonTooltip
      variant="contained"
      color="primary"
      startIcon={<ExitToAppRoundedIcon />}
      onClick={() => setOpen(true)}
      dataCy="button-import"
      dataPerm={PERMISSIONS.RDI_IMPORT_DATA}
      title={t(
        'Program has to be active to create a new RegistrationDataImport',
      )}
      disabled={!isActiveProgram || !selectedProgram?.canImportRdi}
    >
      {t('IMPORT')}
    </ButtonTooltip>
  );

  let importTypeForm;
  switch (importType) {
    case 'kobo':
      importTypeForm = (
        <CreateImportFromKoboForm
          setSubmitForm={setSubmitForm}
          setSubmitDisabled={setSubmitDisabled}
        />
      );
      break;
    case 'excel':
      importTypeForm = (
        <CreateImportFromXlsxForm
          setSubmitForm={setSubmitForm}
          setSubmitDisabled={setSubmitDisabled}
        />
      );
      break;
    case 'programPopulation':
      importTypeForm = (
        <CreateImportFromProgramPopulationForm
          setSubmitForm={setSubmitForm}
          setSubmitDisabled={setSubmitDisabled}
        />
      );
      break;
    default:
      importTypeForm = null;
  }

  if (!open) {
    return openModalButton;
  }

  return (
    <span>
      {openModalButton}
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        scroll="paper"
        aria-labelledby="form-dialog-title"
      >
        <DialogTitleWrapper>
          <DialogTitle>{t('Select File to Import')}</DialogTitle>
        </DialogTitleWrapper>
        <DialogContent>
          <FormControl variant="outlined">
            <StyledInputLabel size="small" htmlFor="import-type-select">
              {t('Import From')}
            </StyledInputLabel>
            <ComboBox
              id="import-type-select"
              value={importType}
              size="small"
              defaultValue=""
              variant="outlined"
              label=""
              onChange={(e: SelectChangeEvent<unknown>) =>
                setImportType(e.target.value as string)
              }
              fullWidth
              data-cy="import-type-select"
            >
              <MenuItem
                data-cy="excel-menu-item"
                key="excel"
                value="excel"
                disabled={rdiImportXlsxDisabled}
              >
                Excel
              </MenuItem>
              <MenuItem
                data-cy="kobo-menu-item"
                key="kobo"
                value="kobo"
                disabled={rdiImportXlsxDisabled}
              >
                Kobo
              </MenuItem>
              <MenuItem
                data-cy="program-population-menu-item"
                key="program-population"
                value="programPopulation"
              >
                Program Population
              </MenuItem>
            </ComboBox>
          </FormControl>
          <Box
            sx={{
              mt: 2,
            }}
          >
            {importTypeForm}
          </Box>
        </DialogContent>
        <StyledDialogFooter data-cy="dialog-actions-container">
          <Button
            variant="text"
            color="primary"
            component="a"
            href={`/api/program/${selectedProgram?.id}/download-template`}
            data-cy="a-download-template"
          >
            {t('DOWNLOAD TEMPLATE')}
          </Button>
          <DialogActions>
            <Button onClick={() => setOpen(false)}>{t('CANCEL')}</Button>
            <Button
              color="primary"
              variant="contained"
              disabled={submitDisabled}
              data-cy="button-import-rdi"
              onClick={submitForm}
            >
              {t('IMPORT')}
            </Button>
          </DialogActions>
        </StyledDialogFooter>
      </Dialog>
    </span>
  );
};
