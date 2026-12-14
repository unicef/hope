import type { ReactElement } from 'react';
import { useArrayToDict } from '@hooks/useArrayToDict';
import { LoadingComponent } from '@core/LoadingComponent';
import { DocumentsTable } from './DocumentsTable';
import { DocumentsToEditTable } from './DocumentsToEditTable';
import { DocumentsToRemoveTable } from './DocumentsToRemoveTable';
import { EntriesTable } from './EntriesTable';
import { IdentitiesTable } from './IdentitiesTable';
import { IdentitiesToEditTable } from './IdentitiesToEditTable';
import { IdentitiesToRemoveTable } from './IdentitiesToRemoveTable';
import { AccountToEditTable } from './AccountToEditTable';
import { AccountTable } from './AccountTable';
import type { GrievanceTicketDetail } from '@restgenerated/models/GrievanceTicketDetail';
import type { FieldAttribute } from '@restgenerated/models/FieldAttribute';
import type { ProgramDetail } from '@restgenerated/models/ProgramDetail';
import { DataCollectingTypeTypeEnum } from '@restgenerated/models/DataCollectingTypeTypeEnum';
import { useQuery } from '@tanstack/react-query';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { useDocumentTypeChoices } from '@hooks/useDocumentTypeChoices';
import { useProgramContext } from 'src/programContext';

interface RequestedIndividualDataChangeTableProps {
  ticket: GrievanceTicketDetail;
  setFieldValue;
  values;
  isEdit;
}

export function RequestedIndividualDataChangeTable({
  setFieldValue,
  ticket,
  values,
  isEdit,
}: RequestedIndividualDataChangeTableProps): ReactElement {
  const { businessAreaSlug } = useBaseUrl();
  const { selectedProgram } = useProgramContext();
  const ticketProgramCode = ticket.individual?.programCode;
  const selectedProgramMatchesTicket = Boolean(
    ticketProgramCode &&
    selectedProgram?.code === ticketProgramCode &&
    selectedProgram?.dataCollectingType?.type,
  );
  const { data: ticketProgram, isLoading: ticketProgramLoading } =
    useQuery<ProgramDetail>({
      queryKey: restQueryKey(RestService.restBusinessAreasProgramsRetrieve, {
        businessAreaSlug,
        code: ticketProgramCode || '',
      }),
      queryFn: () =>
        RestService.restBusinessAreasProgramsRetrieve({
          businessAreaSlug,
          code: ticketProgramCode || '',
        }),
      enabled: Boolean(ticketProgramCode && !selectedProgramMatchesTicket),
    });
  const isSocialDctType =
    (selectedProgramMatchesTicket ? selectedProgram : ticketProgram)
      ?.dataCollectingType?.type === DataCollectingTypeTypeEnum.SOCIAL;

  const { data: addIndividualFieldsData, isLoading: loading } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasGrievanceTicketsAllAddIndividualsFieldsAttributesList,
      { businessAreaSlug },
    ),
    queryFn: () =>
      RestService.restBusinessAreasGrievanceTicketsAllAddIndividualsFieldsAttributesList(
        {
          businessAreaSlug,
        },
      ),
  });

  const { data: editPeopleFieldsData, isLoading: peopleFieldsLoading } =
    useQuery({
      queryKey: restQueryKey(
        RestService.restBusinessAreasGrievanceTicketsAllEditPeopleFieldsAttributesList,
        { businessAreaSlug },
      ),
      queryFn: () =>
        RestService.restBusinessAreasGrievanceTicketsAllEditPeopleFieldsAttributesList(
          { businessAreaSlug },
        ),
    });

  const { data: individualChoicesData, isLoading: individualChoicesLoading } =
    useQuery({
      queryKey: restQueryKey(RestService.restChoicesIndividualsRetrieve),
      queryFn: () => RestService.restChoicesIndividualsRetrieve(),
    });

  const { data: documentTypeChoices } = useDocumentTypeChoices();

  const { data: countriesData, isLoading: countriesLoading } = useQuery({
    queryKey: restQueryKey(RestService.restChoicesCountriesList),
    queryFn: () => RestService.restChoicesCountriesList(),
  });

  const {
    data: financialInstitutionChoices,
    isLoading: financialInstitutionChoicesLoading,
  } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasFinancialInstitutionsChoicesList,
      { businessAreaSlug },
    ),
    queryFn: () =>
      RestService.restBusinessAreasFinancialInstitutionsChoicesList({
        businessAreaSlug,
      }),
  });

  const individualParams = {
    businessAreaSlug,
    programCode: ticket.individual?.programCode,
    id: ticket.individual?.id,
  };
  const { data: individual, isLoading: individualLoading } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasProgramsIndividualsRetrieve,
      individualParams,
    ),
    queryFn: () => {
      if (!individualParams.id) return null;
      return RestService.restBusinessAreasProgramsIndividualsRetrieve(
        individualParams,
      );
    },
  });

  const individualData = {
    ...ticket.ticketDetails?.individualData,
  };
  const {
    documents,
    identities,
    previousDocuments,
    documentsToRemove,
    documentsToEdit,
    previousIdentities,
    identitiesToRemove,
    identitiesToEdit,
    accounts,
    accountsToEdit,
    flexFields,
    ...restIndividualData
  } = individualData;
  const entries = restIndividualData && Object.entries(restIndividualData);
  const entriesFlexFields = flexFields && Object.entries(flexFields);
  //@ts-ignore
  const individualFieldsDict = useArrayToDict(
    addIndividualFieldsData,
    'name',
    '*',
  );
  const peopleFieldsDict = useArrayToDict(
    editPeopleFieldsData as unknown as FieldAttribute[],
    'name',
    '*',
  );
  const fieldsDict = isSocialDctType
    ? { ...individualFieldsDict, ...peopleFieldsDict }
    : { ...peopleFieldsDict, ...individualFieldsDict };
  const countriesDict = useArrayToDict(countriesData, 'value', 'name');
  const documentTypeDict = useArrayToDict(documentTypeChoices, 'value', 'name');
  const identityTypeDict = useArrayToDict(
    individualChoicesData?.identityTypeChoices,
    'value',
    'name',
  );
  const accountFinancialInstitutionsDict = useArrayToDict(
    financialInstitutionChoices,
    'value',
    'name',
  );

  if (
    loading ||
    peopleFieldsLoading ||
    individualChoicesLoading ||
    countriesLoading ||
    financialInstitutionChoicesLoading ||
    ticketProgramLoading ||
    !fieldsDict ||
    !countriesDict ||
    !documentTypeDict ||
    !identityTypeDict ||
    !accountFinancialInstitutionsDict ||
    individualLoading
  ) {
    return <LoadingComponent />;
  }

  return (
    <div>
      {entries?.length || entriesFlexFields?.length ? (
        <EntriesTable
          values={values}
          isEdit={isEdit}
          fieldsDict={fieldsDict}
          countriesDict={countriesDict}
          ticket={ticket}
          entries={entries}
          entriesFlexFields={entriesFlexFields}
          setFieldValue={setFieldValue}
          individual={individual}
        />
      ) : null}
      {documents?.length ? (
        <DocumentsTable
          values={values}
          isEdit={isEdit}
          ticket={ticket}
          documents={documents}
          setFieldValue={setFieldValue}
          documentTypeDict={documentTypeDict}
          countriesDict={countriesDict}
        />
      ) : null}
      {documentsToEdit?.length
        ? documentsToEdit.map((document, index) => {
            return (
              <DocumentsToEditTable
                key={document.previousValue.number}
                values={values}
                isEdit={isEdit}
                ticket={ticket}
                setFieldValue={setFieldValue}
                documentTypeDict={documentTypeDict}
                countriesDict={countriesDict}
                index={index}
                document={document}
              />
            );
          })
        : null}
      {identities?.length ? (
        <IdentitiesTable
          values={values}
          isEdit={isEdit}
          ticket={ticket}
          setFieldValue={setFieldValue}
          documentTypeDict={documentTypeDict}
          countriesDict={countriesDict}
          identityTypeDict={identityTypeDict}
          document={document}
          identities={identities}
        />
      ) : null}
      {identitiesToEdit?.length
        ? identitiesToEdit.map((identity, index) => (
            <IdentitiesToEditTable
              key={identity.previousValue.number}
              values={values}
              isEdit={isEdit}
              ticket={ticket}
              setFieldValue={setFieldValue}
              countriesDict={countriesDict}
              index={index}
              identity={identity}
            />
          ))
        : null}
      {accounts?.length
        ? accounts.map((account, index) => (
            <AccountTable
              key={account.id}
              values={values}
              isEdit={isEdit}
              ticket={ticket}
              setFieldValue={setFieldValue}
              index={index}
              account={account}
              accountFinancialInstitutionsDict={
                accountFinancialInstitutionsDict
              }
            />
          ))
        : null}
      {accountsToEdit?.length
        ? accountsToEdit.map((account, index) => (
            <AccountToEditTable
              key={account.id}
              values={values}
              isEdit={isEdit}
              ticket={ticket}
              setFieldValue={setFieldValue}
              index={index}
              account={account}
              accountFinancialInstitutionsDict={
                accountFinancialInstitutionsDict
              }
            />
          ))
        : null}
      {documentsToRemove?.length ? (
        <DocumentsToRemoveTable
          values={values}
          isEdit={isEdit}
          ticket={ticket}
          setFieldValue={setFieldValue}
          countriesDict={countriesDict}
          documentsToRemove={documentsToRemove}
          previousDocuments={previousDocuments}
        />
      ) : null}
      {identitiesToRemove?.length ? (
        <IdentitiesToRemoveTable
          values={values}
          isEdit={isEdit}
          ticket={ticket}
          setFieldValue={setFieldValue}
          countriesDict={countriesDict}
          identitiesToRemove={identitiesToRemove}
          previousIdentities={previousIdentities}
        />
      ) : null}
    </div>
  );
}
