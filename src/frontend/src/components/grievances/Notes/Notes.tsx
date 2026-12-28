import { Avatar, Box, Grid, Paper, Typography } from '@mui/material';
import { ResponsiveGrid, responsiveValue } from 'src/responsive';
import { Field, Form, Formik } from 'formik';
import { useTranslation } from 'react-i18next';
import { useParams } from 'react-router-dom';
import styled from 'styled-components';
import * as Yup from 'yup';
import { FormikTextField } from '@shared/Formik/FormikTextField';
import type { ApiErrorShape } from '@utils/utils';
import { renderUserName, showApiErrorMessages } from '@utils/utils';
import { LoadingButton } from '@core/LoadingButton';
import { Title } from '@core/Title';
import { UniversalMoment } from '@core/UniversalMoment';
import { useProgramContext } from '../../../programContext';
import type { ReactElement } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { RestService } from '@restgenerated/services/RestService';
import { restQueryKey } from '@utils/queryKeys';
import { useBaseUrl } from '@hooks/useBaseUrl';
import type { GrievanceTicketDetail } from '@restgenerated/models/GrievanceTicketDetail';
import type { GrievanceCreateNote } from '@restgenerated/models/GrievanceCreateNote';
import { useSnackbar } from '@hooks/useSnackBar';

const Name = styled.span`
  font-size: 16px;
`;
const Date = styled.span`
  font-size: 12px;
  color: #848484;
`;
const DescMargin = styled.div`
  margin-bottom: 35px;
`;
const StyledBox = styled(Paper)`
  display: flex;
  flex-direction: column;
  width: 100%;
  padding: 26px 22px;
`;

export function Notes({
  notes,
  canAddNote,
}: {
  notes: GrievanceTicketDetail['ticketNotes'];
  canAddNote: boolean;
}): ReactElement {
  const { t } = useTranslation();
  const { businessAreaSlug, programCode } = useBaseUrl();
  const { showMessage } = useSnackbar();

  const profileParams = {
    businessAreaSlug,
    program: programCode === 'all' ? undefined : programCode,
  };
  const { data: meData, isLoading: meLoading } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasUsersProfileRetrieve,
      profileParams,
    ),
    queryFn: () => {
      return RestService.restBusinessAreasUsersProfileRetrieve(profileParams);
    },
    staleTime: 5 * 60 * 1000, // Data is considered fresh for 5 minutes
    gcTime: 30 * 60 * 1000, // Keep unused data in cache for 30 minutes
    refetchOnWindowFocus: false, // Don't refetch when window regains focus
  });

  const { id } = useParams();
  const { isActiveProgram } = useProgramContext();
  const queryClient = useQueryClient();

  const { mutate, isPending: loading } = useMutation({
    mutationFn: (params: GrievanceCreateNote) => {
      return RestService.restBusinessAreasGrievanceTicketsCreateNoteCreate({
        businessAreaSlug,
        id: id,
        formData: params,
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: restQueryKey(
          RestService.restBusinessAreasGrievanceTicketsRetrieve,
        ),
      });
    },
    onError: (error: ApiErrorShape) => {
      showApiErrorMessages(error, showMessage);
    },
  });

  if (meLoading || !meData) {
    return null;
  }

  const note = (
    name: string,
    date: string,
    description: string,
    noteId: string,
  ): ReactElement => (
    <Grid container key={noteId} data-cy="note-row">
      <Grid size={{ xs: 2 }}>
        <Avatar alt={`${name} picture`} src="/static/images/avatar/1.jpg" />
      </Grid>
      <Grid size={{ xs: 10 }}>
        <Grid size={{ xs: 12 }}>
          <Box
            data-cy="note-name"
            sx={{
              display: 'flex',
              flexWrap: responsiveValue('wrap', 'nowrap'),
              justifyContent: 'space-between',
            }}
          >
            <Name data-cy="note-author">{name}</Name>
            <Date data-cy="note-date">
              <UniversalMoment withTime>{date}</UniversalMoment>
            </Date>
          </Box>
        </Grid>
        <Grid size={{ xs: 12 }}>
          <DescMargin>
            <p data-cy="note-description">{description}</p>
          </DescMargin>
        </Grid>
      </Grid>
    </Grid>
  );

  const mappedNotes = notes?.map((el) =>
    note(renderUserName(el.createdBy), el.createdAt, el.description, el.id),
  );

  const initialValues: { [key: string]: string } = {
    newNote: '',
  };

  const validationSchema = Yup.object().shape({
    newNote: Yup.string().required(t('Note cannot be empty')),
  });

  const myName = `${meData.firstName || meData.email}`;

  return (
    <ResponsiveGrid size="twoThirds">
      <Box
        sx={{
          p: responsiveValue(2, 3),
        }}
      >
        <Formik
          initialValues={initialValues}
          onSubmit={(values, { resetForm }) => {
            mutate({
              description: values.newNote,
            });
            resetForm({});
          }}
          validationSchema={validationSchema}
        >
          {({ submitForm }) => (
            <StyledBox>
              <Title>
                <Typography variant="h6">Notes</Typography>
              </Title>
              {mappedNotes}
              {canAddNote && (
                <Grid container>
                  <Grid size={{ xs: 2 }}>
                    <Avatar src={myName} alt={myName} />
                  </Grid>
                  <Grid size={{ xs: 10 }}>
                    <Grid size={{ xs: 12 }}>
                      <Box
                        sx={{
                          display: 'flex',
                          justifyContent: 'space-between',
                        }}
                      >
                        <Name>{renderUserName(meData)}</Name>
                      </Box>
                    </Grid>
                    <Grid size={{ xs: 12 }}>
                      <DescMargin>
                        <Form>
                          <Field
                            name="newNote"
                            multiline
                            fullWidth
                            variant="filled"
                            label="Add a note ..."
                            component={FormikTextField}
                          />
                          <Box
                            sx={{
                              mt: 2,
                              display: 'flex',
                              justifyContent: 'flex-end',
                            }}
                          >
                            <LoadingButton
                              data-cy="button-add-note"
                              loading={loading}
                              color="primary"
                              variant="contained"
                              onClick={submitForm}
                              disabled={!isActiveProgram}
                            >
                              {t('Add New Note')}
                            </LoadingButton>
                          </Box>
                        </Form>
                      </DescMargin>
                    </Grid>
                  </Grid>
                </Grid>
              )}
            </StyledBox>
          )}
        </Formik>
      </Box>
    </ResponsiveGrid>
  );
}
