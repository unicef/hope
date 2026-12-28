import styled from 'styled-components';
import SearchIcon from '@mui/icons-material/Search';
import type { ReactElement } from 'react';

const LookUp = styled.div`
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1.5px solid #043e91;
  border-radius: 5px;
  color: #033f91;
  font-size: 16px;
  text-align: center;
  padding: 25px;
  font-weight: 500;
  cursor: pointer;
`;
const LookUpPlaceholder = styled.div`
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1.5px solid #a0b6d6;
  border-radius: 5px;
  color: #a0b6d6;
  font-size: 16px;
  text-align: center;
  padding: 25px;
  font-weight: 500;
  cursor: pointer;
`;
const MarginRightSpan = styled.span`
  margin-right: 5px;
`;

export function LookUpButton({
  title,
  handleClick,
  placeholder,
  dataCy = 'look-up-button',
}: {
  title: string;
  handleClick?: () => void;
  placeholder?: boolean;
  dataCy?: string;
}): ReactElement {
  return placeholder ? (
    <LookUpPlaceholder onClick={() => null}>
      <MarginRightSpan>
        <SearchIcon />
      </MarginRightSpan>
      <span>{title}</span>
    </LookUpPlaceholder>
  ) : (
    <LookUp data-cy={dataCy} onClick={handleClick}>
      <MarginRightSpan>
        <SearchIcon />
      </MarginRightSpan>
      <span>{title}</span>
    </LookUp>
  );
}
