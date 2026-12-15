import { api, handleApiResponse, handleMutationError } from './api';
import type { PaymentPlanBulkAuthorizationResponse } from '@restgenerated/models/PaymentPlanBulkAuthorizationResponse';
import { deepCamelize } from '@utils/utils';

interface BulkActionPaymentPlansManagerialProps {
  businessAreaSlug: string;
  ids: string[];
  action: string;
  comment?: string;
}

export const bulkActionPaymentPlansManagerial = async ({
  businessAreaSlug,
  ids,
  action,
  comment,
}: BulkActionPaymentPlansManagerialProps): Promise<PaymentPlanBulkAuthorizationResponse | null> => {
  const payload: { ids: string[]; action: string; comment?: string } = {
    ids,
    action,
  };

  if (comment) {
    payload.comment = comment;
  }

  try {
    const response = await api.post(
      `business-areas/${businessAreaSlug}/payments/payment-plans-managerial/bulk-action/`,
      payload,
    );
    return response.data
      ? (deepCamelize(response.data) as PaymentPlanBulkAuthorizationResponse)
      : null;
  } catch (error) {
    handleMutationError(error, 'perform bulk action on payment plans');
  }
};

export const deleteSupportingDocument = async (
  businessArea: string,
  programId: string,
  ownerPath: string,
  fileId: string,
): Promise<{ success: boolean }> => {
  try {
    await api.delete(
      `business-areas/${businessArea}/programs/${programId}/${ownerPath}/supporting-documents/${fileId}/`,
    );
    return { success: true };
  } catch (error) {
    handleMutationError(error, 'delete supporting document');
  }
};

export const uploadSupportingDocument = async (
  businessArea: string,
  programId: string,
  ownerPath: string,
  file: File,
  title: string,
): Promise<any> => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('title', title);

  try {
    const response = await api.post(
      `business-areas/${businessArea}/programs/${programId}/${ownerPath}/supporting-documents/`,
      formData,
    );
    return response.data;
  } catch (error) {
    handleMutationError(error, 'upload supporting document');
  }
};

export const fetchSupportingDocument = async (
  businessAreaSlug: string,
  programId: string,
  ownerPath: string,
  fileId: string,
  fileName: string,
): Promise<any> => {
  return handleApiResponse(
    api.get(
      `business-areas/${businessAreaSlug}/programs/${programId}/${ownerPath}/supporting-documents/${fileId}/download/`,
      {},
      fileName,
    ),
  );
};
