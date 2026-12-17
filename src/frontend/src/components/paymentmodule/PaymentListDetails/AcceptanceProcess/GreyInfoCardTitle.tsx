import { Box } from '@mui/material';
import styled from 'styled-components';
import { UniversalMoment } from '@core/UniversalMoment';
import type { ReactElement } from 'react';

const GreyTitle = styled.div`
  color: #7c8990;
  text-transform: uppercase;
  font-size: 12px;
`;

interface GreyInfoCardTitleProps {
  message: string;
  date: string;
}

export function GreyInfoCardTitle({
  message,
  date,
}: GreyInfoCardTitleProps): ReactElement {
  return (
    <Box
      sx={{
        p: 3,
      }}
    >
      <GreyTitle>
        {message} on <UniversalMoment>{date}</UniversalMoment>
      </GreyTitle>
    </Box>
  );
}
