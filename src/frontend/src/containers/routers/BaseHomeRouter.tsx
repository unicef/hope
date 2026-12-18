import CssBaseline from '@mui/material/CssBaseline';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import styled from 'styled-components';
import { AppBar } from '@components/core/AppBar';
import { Drawer } from '@components/core/Drawer/Drawer';
import { LoadingComponent } from '@components/core/LoadingComponent';
import { useBaseUrl } from '@hooks/useBaseUrl';
import { styled as MuiStyled } from '@mui/system';
import { theme } from 'src/theme';
import type { FC } from 'react';
import { useEffect, useState } from 'react';
import { RestService } from '@restgenerated/index';
import { ApiError } from '@restgenerated/core/ApiError';
import { useQuery } from '@tanstack/react-query';
import { restQueryKey } from '@utils/queryKeys';
import { TimezoneProvider } from 'src/timezoneContext';
import { responsiveValue, useIsMobile } from 'src/responsive';
import { useProgramContext } from 'src/programContext';

const Root = styled.div`
  display: flex;
  width: 100vw;
`;

const MainContent = MuiStyled('div')({
  padding: '0px 1px',
  transition: 'margin-left 225ms cubic-bezier(0, 0, 0.2, 1) 0ms',
  width: '100%',
  flexGrow: 1,
  height: '100vh',
  overflow: 'auto',
});

const AppBarSpacer = MuiStyled('div')(() => ({
  ...theme.mixins.toolbar,
}));

export const BaseHomeRouter: FC = () => {
  const isMobile = useIsMobile();
  const [desktopOpen, setDesktopOpen] = useState(true);
  const [mobileOpen, setMobileOpen] = useState(false);
  const open = isMobile ? mobileOpen : desktopOpen;
  const { businessArea, programCode, isAllPrograms } = useBaseUrl();
  const { selectedProgram } = useProgramContext();
  const location = useLocation();
  const navigate = useNavigate();
  const setOpen = isMobile ? setMobileOpen : setDesktopOpen;
  const handleDrawerOpen = (): void => {
    setOpen(true);
  };
  const handleDrawerClose = (): void => {
    setOpen(false);
  };

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  const profileParams = {
    businessAreaSlug: businessArea,
    program: programCode === 'all' ? undefined : programCode,
  };

  const {
    data: profileData,
    isLoading: profileLoading,
    error: profileError,
  } = useQuery({
    queryKey: restQueryKey(
      RestService.restBusinessAreasUsersProfileRetrieve,
      profileParams,
    ),
    queryFn: () => {
      return RestService.restBusinessAreasUsersProfileRetrieve(profileParams);
    },
    retry: false,
    staleTime: 5 * 60 * 1000, // Data is considered fresh for 5 minutes
    gcTime: 30 * 60 * 1000, // Keep unused data in cache for 30 minutes
    refetchOnWindowFocus: false, // Don't refetch when window regains focus
  });

  const isBusinessAreaValid =
    !profileData ||
    profileData.businessAreas.some((el) => el.slug === businessArea);

  // Only a real 404 means "not found"; any other failure is an error, not a missing page.
  // An expired session never gets here: the REST client redirects to login and leaves the query pending.
  let redirectTo: string | null = null;
  if (profileError) {
    redirectTo =
      profileError instanceof ApiError && profileError.status === 404
        ? '/404'
        : '/error';
  } else if (!isBusinessAreaValid) {
    redirectTo = '/404';
  }

  useEffect(() => {
    if (redirectTo) navigate(redirectTo, { replace: true });
  }, [redirectTo, navigate]);

  if (redirectTo) {
    return null;
  }

  if (!profileData || profileLoading) {
    return <LoadingComponent />;
  }

  // GlobalProgramSelect (in the AppBar) fills the programme context from the URL. Until it
  // matches, pages would render with a null or previous programme (e.g. "undefined Size" labels).
  const programContextReady =
    isAllPrograms || selectedProgram?.code === programCode;

  return (
    <TimezoneProvider timezone={profileData.effectiveTimezone ?? 'UTC'}>
      <Root>
        <CssBaseline />
        {/* On mobile the drawer overlays the page, so the app bar never shifts. */}
        <AppBar open={!isMobile && open} handleDrawerOpen={handleDrawerOpen} />
        <Drawer
          open={open}
          handleDrawerClose={handleDrawerClose}
          currentLocation={location.pathname}
          dataCy="side-nav"
        />
        <MainContent
          data-cy="main-content"
          // Lets wide content (tables) scroll inside the page instead of widening it.
          sx={{ minWidth: responsiveValue<number | string>(0, 'auto') }}
        >
          <AppBarSpacer />
          {programContextReady ? <Outlet /> : <LoadingComponent />}
        </MainContent>
      </Root>
    </TimezoneProvider>
  );
};
