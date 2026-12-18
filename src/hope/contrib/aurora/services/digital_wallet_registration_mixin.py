import abc
from functools import cached_property
import uuid

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from hope.contrib.aurora.services.base_flex_registration_service import BaseRegistrationService
from hope.models import (
    AccountAttachment,
    AccountType,
    DeliveryMechanism,
    FinancialInstitution,
    PendingAccount,
    PendingIndividual,
)


class DigitalWalletRegistrationMixin(BaseRegistrationService, abc.ABC):
    """Shared by registrations that store a crypto wallet on a ``PendingAccount``.

    The account type is taken from the ``transfer_to_digital_wallet`` delivery mechanism so it always matches
    payout, and its financial institution is the generic one for that account type.
    """

    DIGITAL_WALLET_DELIVERY_MECHANISM_CODE = "transfer_to_digital_wallet"
    # field name -> (attachment title, extra); extra marks a picture that is not of the account itself
    WALLET_IMAGES: dict[str, tuple[str, bool]] = {}

    def _decode_wallet_images(self, individual_dict: dict) -> dict[str, ContentFile]:
        images = {}
        for field_name in self.WALLET_IMAGES:
            if not (image_base64 := individual_dict.get(field_name)):
                continue
            image = self._prepare_picture_from_base64(image_base64, str(uuid.uuid4()))
            if image.size > AccountAttachment.FILE_SIZE_LIMIT:
                raise ValidationError(
                    {field_name: [f"File size must be ≤ {AccountAttachment.FILE_SIZE_LIMIT // (1024 * 1024)}MB."]}
                )
            images[field_name] = image
        return images

    def _create_wallet_attachments(self, account: PendingAccount, wallet_images: dict[str, ContentFile]) -> None:
        AccountAttachment.objects.bulk_create(
            [
                AccountAttachment(account=account, title=title, extra=extra, file=wallet_images[field_name])
                for field_name, (title, extra) in self.WALLET_IMAGES.items()
                if field_name in wallet_images
            ]
        )

    def _build_wallet_account(self, individual_dict: dict, individual: PendingIndividual) -> PendingAccount | None:
        wallet_address = (individual_dict.get("wallet_address_i_c") or "").strip()
        if not wallet_address:
            return None
        return PendingAccount(
            individual=individual,
            account_type=self._digital_wallet_account_type,
            number=wallet_address,
            financial_institution=self._digital_wallet_financial_institution,
            data={
                "wallet_address": wallet_address,
                "wallet_name": (individual_dict.get("wallet_name_i_c") or "").strip(),
            },
        )

    @cached_property
    def _digital_wallet_account_type(self) -> AccountType:
        delivery_mechanism = DeliveryMechanism.objects.filter(code=self.DIGITAL_WALLET_DELIVERY_MECHANISM_CODE).first()
        if not delivery_mechanism or not delivery_mechanism.account_type:
            raise ValidationError(
                f"Delivery mechanism '{self.DIGITAL_WALLET_DELIVERY_MECHANISM_CODE}' has no account type "
                "configured; sync it from the Payment Gateway before importing digital wallets."
            )
        return delivery_mechanism.account_type

    @cached_property
    def _digital_wallet_financial_institution(self) -> FinancialInstitution:
        return FinancialInstitution.get_generic_one(self._digital_wallet_account_type.key, is_valid_iban=False)
