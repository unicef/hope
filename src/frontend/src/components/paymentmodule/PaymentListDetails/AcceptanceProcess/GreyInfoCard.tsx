import { Box } from '@mui/material';
import styled from 'styled-components';
import { UniversalMoment } from '@core/UniversalMoment';
import { GreyInfoCardTitle } from './GreyInfoCardTitle';
import { MessageDialog } from './MessageDialog';
import type { ReactElement } from 'react';
import type { ApprovalProcess } from '@restgenerated/models/ApprovalProcess';
import { responsiveValue } from 'src/responsive';

const GreyText = styled.div`
  color: #9e9e9e;
`;

const IconPlaceholder = styled.div`
  width: 16px;
  height: 16px;
`;

const GreyBox = styled(Box)`
  background-color: #f4f5f6;
`;

interface GreyInfoCardProps {
  topMessage: string;
  topDate: string;
  approvals: ApprovalProcess['actions'];
  author?: string;
}

export function GreyInfoCard({
  topMessage,
  topDate,
  approvals,
  author,
}: GreyInfoCardProps): ReactElement {
  const mappedApprovals = approvals?.map((action) => {
    const { info, createdAt, comment } = action;
    return (
      info && (
        <Box
          key={createdAt}
          sx={{
            alignItems: 'center',
            display: 'flex',
            flexWrap: responsiveValue('wrap', 'nowrap'),
          }}
        >
          {info}
          <Box
            sx={{
              ml: 1,
            }}
          >
            <GreyText>
              on <UniversalMoment>{createdAt}</UniversalMoment>
            </GreyText>
          </Box>
          <Box
            sx={{
              p: 1,
              ml: 1,
            }}
          >
            {comment ? (
              <MessageDialog
                comment={comment}
                date={createdAt}
                author={author}
              />
            ) : (
              <IconPlaceholder />
            )}
          </Box>
        </Box>
      )
    );
  });

  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <GreyInfoCardTitle message={topMessage} date={topDate} />
      <GreyBox
        sx={{
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          mx: responsiveValue(0, 3),
          p: 3,
        }}
      >
        {mappedApprovals}
      </GreyBox>
    </Box>
  );
}
