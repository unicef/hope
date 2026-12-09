// Country Search spans every programme in a business area, so there is no
// programme context to tell People (social worker) programmes apart. The
// backend marks each row with `isSocialWorkerProgram` instead.

export const isSocialWorkerProgram = (
  source: { isSocialWorkerProgram?: boolean } | null | undefined,
): boolean => source?.isSocialWorkerProgram === true;

export const getPersonDetailsPath = (
  businessArea: string,
  programCode: string | undefined,
  id: string,
  socialWorkerProgram: boolean,
): string =>
  `/${businessArea}/programs/${programCode}/population/${
    socialWorkerProgram ? 'people' : 'individuals'
  }/${id}`;
