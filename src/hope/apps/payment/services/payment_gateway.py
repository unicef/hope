from _decimal import Decimal
import dataclasses
from enum import Enum
import logging
from typing import Any, Self, cast

from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet
from django.utils import timezone
from django.utils.timezone import now
from rest_framework import serializers

from hope.apps.activity_log.utils import copy_model_object
from hope.apps.core.api.mixins import BaseAPI
from hope.apps.core.timezones import to_utc_midnight
from hope.apps.core.utils import chunks
from hope.apps.payment.flows import PaymentListFlow
from hope.apps.payment.services.handle_total_cash_in_households import handle_total_cash_in_specific_households
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.utils import (
    bulk_log_payment_changes,
    get_payment_delivered_quantity_status_and_value,
    get_quantity_in_usd,
    inactive_currency_reason,
    log_payment_list_change,
    to_decimal,
)
from hope.models import (
    AccountType,
    DeliveryMechanism,
    DeliveryMechanismConfig,
    FinancialInstitution,
    FinancialInstitutionMapping,
    FinancialServiceProvider,
    FspNameMapping,
    Payment,
    PaymentList,
    PaymentListSplit,
    User,
)

logger = logging.getLogger(__name__)


class FlexibleArgumentsDataclassMixin:
    @classmethod
    def create_from_dict(cls, _dict: dict) -> Self:
        class_fields = {f.name for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
        return cls(**{k: v for k, v in _dict.items() if k in class_fields})


class ReadOnlyModelSerializer(serializers.ModelSerializer):
    def get_fields(self, *args: list, **kwargs: dict) -> dict:
        fields = super().get_fields(*args, **kwargs)
        for field in fields:
            fields[field].read_only = True
        return fields


class PaymentInstructionStatus(Enum):
    DRAFT = "DRAFT"
    OPEN = "OPEN"
    READY = "READY"
    CLOSED = "CLOSED"
    ABORTED = "ABORTED"
    PROCESSED = "PROCESSED"
    FINALIZED = "FINALIZED"


class PaymentInstructionFromSplitSerializer(ReadOnlyModelSerializer):
    remote_id = serializers.CharField(source="id")
    external_code = serializers.SerializerMethodField()
    fsp = serializers.CharField(source="payment_list.financial_service_provider.payment_gateway_id", read_only=True)
    payload = serializers.SerializerMethodField()
    country = serializers.SerializerMethodField()
    delivery_mechanism = serializers.CharField(source="payment_list.delivery_mechanism.code", read_only=True)

    def get_country(self, obj: PaymentListSplit) -> str:
        business_area = obj.payment_list.business_area
        payment_country = business_area.payment_countries.first()
        return payment_country.iso_code3 if payment_country else ""

    def get_payload(self, obj: Any) -> dict:
        business_area = obj.payment_list.business_area
        payment_country = business_area.payment_countries.first()
        payload = {
            "destination_currency": obj.payment_list.currency.code if obj.payment_list.currency else None,
            "user": self.context["user_email"],
            "config_key": business_area.code,
            "delivery_mechanism": obj.payment_list.delivery_mechanism.code,
            "office": business_area.slug,
            "country": payment_country.iso_code3 if payment_country else None,
        }
        if payment_country:  # TODO temporary solution
            payload["destination_country_iso_code3"] = payment_country.iso_code3
            payload["destination_country_iso_code2"] = payment_country.iso_code2
        return payload

    def get_external_code(self, obj: Any) -> str:
        return f"{obj.payment_list.unicef_id}-{obj.order}"

    class Meta:
        model = PaymentListSplit
        fields = [
            "remote_id",
            "external_code",
            "fsp",
            "payload",
            "country",
            "delivery_mechanism",
        ]


class PaymentPayloadSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, required=True)
    phone_no = serializers.CharField(required=False, allow_blank=True)
    last_name = serializers.CharField(required=False, allow_blank=True)
    first_name = serializers.CharField(required=False, allow_blank=True)
    middle_name = serializers.CharField(required=False, allow_blank=True)
    full_name = serializers.CharField(required=False, allow_blank=True)
    origination_currency = serializers.CharField(required=False)
    delivery_mechanism = serializers.CharField(required=True)
    account_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    account = serializers.DictField(required=False)


class PaymentSerializer(ReadOnlyModelSerializer):
    remote_id = serializers.CharField(source="id")
    record_code = serializers.CharField(source="unicef_id")
    payload = serializers.SerializerMethodField()
    extra_data = serializers.SerializerMethodField()

    def _map_financial_institution(self, obj: Payment, account_data: dict) -> dict:
        financial_institution_pk = account_data.get("financial_institution_pk") or account_data.get(
            "financial_institution"
        )
        if financial_institution_pk:
            financial_institution = FinancialInstitution.objects.get(pk=financial_institution_pk)
            if financial_institution.is_generic:
                return account_data
            try:
                fsp_mapping = FinancialInstitutionMapping.objects.get(
                    financial_institution=financial_institution,
                    financial_service_provider=obj.financial_service_provider,
                )
                account_data["service_provider_code"] = fsp_mapping.code

            except FinancialInstitutionMapping.DoesNotExist:
                logger.error(
                    "No Financial Institution Mapping found for"
                    " financial_institution %s, fsp %s, payment %s, collector %s.",
                    financial_institution,
                    obj.financial_service_provider,
                    obj.id,
                    obj.collector,
                )

        elif financial_institution_code := account_data.get("code"):
            # financial_institution_code is now collected as a specific fsp code (uba_code)
            uba_fsp = FinancialServiceProvider.objects.get(name="United Bank for Africa - Nigeria")
            if financial_institution_code and obj.financial_service_provider == uba_fsp:
                account_data["service_provider_code"] = financial_institution_code

            else:
                try:
                    uba_mapping = FinancialInstitutionMapping.objects.get(
                        code=financial_institution_code,
                        financial_service_provider=uba_fsp,
                    )
                    fsp_mapping = FinancialInstitutionMapping.objects.get(
                        financial_institution=uba_mapping.financial_institution,
                        financial_service_provider=obj.financial_service_provider,
                    )
                    account_data["service_provider_code"] = fsp_mapping.code

                except FinancialInstitutionMapping.DoesNotExist:
                    logger.error(
                        "No Financial Institution Mapping found for"
                        " financial_institution_code %s, fsp %s, payment %s, collector %s.",
                        financial_institution_code,
                        obj.financial_service_provider,
                        obj.id,
                        obj.collector,
                    )

        return account_data

    def get_extra_data(self, obj: Payment) -> dict:
        snapshot = getattr(obj, "household_snapshot", None)
        if not snapshot:
            raise PaymentGatewayAPI.PaymentGatewayAPIError(f"Not found snapshot for Payment {obj.unicef_id}")

        return snapshot.snapshot_data

    def get_payload(self, obj: Payment) -> dict:
        snapshot_data = self.get_extra_data(obj)
        collector_data = snapshot_data.get(f"{obj.collector_type}_collector".lower(), {})
        account_data = collector_data.get("account_data", {})
        account_type = obj.delivery_type.account_type and obj.delivery_type.account_type.key

        payload_data = {
            "amount": obj.entitlement_quantity,
            "delivery_mechanism": obj.delivery_type.code,
            "account_type": account_type,
            "collector_id": collector_data.get("unicef_id", ""),
            "phone_no": collector_data.get("phone_no", ""),
            "last_name": collector_data.get("family_name_latin") or collector_data.get("family_name", ""),
            "first_name": collector_data.get("given_name_latin") or collector_data.get("given_name", ""),
            "full_name": collector_data.get("full_name_latin") or collector_data.get("full_name", ""),
            "middle_name": collector_data.get("middle_name_latin") or collector_data.get("middle_name", ""),
        }

        if account_data:
            account_data = account_data.copy()
            if not account_data.get("service_provider_code"):
                # Backward-compatible fallback for snapshots created before service_provider_code was resolved.
                account_data = self._map_financial_institution(obj, account_data)
            payload_data["account"] = account_data

        payload = PaymentPayloadSerializer(data=payload_data)
        if not payload.is_valid():
            raise PaymentGatewayAPI.PaymentGatewayAPIError(payload.errors)

        fsp_extra_fields = {key: value for key, value in obj.fsp_extra_fields.items() if key not in payload.fields}
        return {**fsp_extra_fields, **payload.data}

    class Meta:
        model = Payment
        fields = [
            "remote_id",
            "record_code",
            "payload",
            "extra_data",
        ]


@dataclasses.dataclass()
class PaymentRecordData(FlexibleArgumentsDataclassMixin):
    id: int
    remote_id: str
    created: str
    modified: str
    record_code: str
    parent: str
    status: str
    auth_code: str
    fsp_code: str
    payout_amount: float | None = None
    payout_date: str | None = None
    message: str | None = None

    def get_hope_status(self, entitlement_quantity: Decimal) -> str:
        def get_transferred_status_based_on_delivery_amount() -> str:
            try:
                (
                    _hope_status,
                    _quantity,
                ) = get_payment_delivered_quantity_status_and_value(self.payout_amount, entitlement_quantity)
            except ValueError:
                logger.warning("Invalid delivered_quantity %s for Payment %s", self.payout_amount, self.remote_id)
                _hope_status = Payment.STATUS_ERROR
            return _hope_status

        mapping = {
            "PENDING": Payment.STATUS_SENT_TO_PG,
            "TRANSFERRED_TO_FSP": Payment.STATUS_SENT_TO_FSP,
            "TRANSFERRED_TO_BENEFICIARY": get_transferred_status_based_on_delivery_amount,
            "REFUND": Payment.STATUS_NOT_DISTRIBUTED,
            "PURGED": Payment.STATUS_NOT_DISTRIBUTED,
            "ERROR": Payment.STATUS_ERROR,
            "CANCELLED": Payment.STATUS_MANUALLY_CANCELLED,
        }

        hope_status = mapping.get(self.status)
        if not hope_status:
            logger.warning("Invalid Payment status: %s", self.status)
            hope_status = Payment.STATUS_ERROR

        return cast("str", hope_status() if callable(hope_status) else hope_status)


@dataclasses.dataclass()
class PaymentInstructionData(FlexibleArgumentsDataclassMixin):
    remote_id: str
    external_code: str
    status: str  # "DRAFT"
    fsp: str
    system: int
    payload: dict
    id: int | None = None


@dataclasses.dataclass()
class FspConfig(FlexibleArgumentsDataclassMixin):
    id: int
    key: str
    delivery_mechanism: int
    delivery_mechanism_name: str
    country: str | None = None
    label: str | None = None
    required_fields: list[str] | None = None


@dataclasses.dataclass()
class FspData(FlexibleArgumentsDataclassMixin):
    id: int
    remote_id: str
    name: str
    vendor_number: str
    configs: list[FspConfig | dict]

    def __post_init__(self) -> None:
        self.configs = [
            FspConfig.create_from_dict(config)  # type: ignore
            for config in self.configs
        ]


@dataclasses.dataclass()
class AccountTypeData(FlexibleArgumentsDataclassMixin):
    id: str
    key: str
    label: str
    unique_fields: list[str]


# Based on this response fsp.names_mappings table is created and FspConfig table is populated with required fields
@dataclasses.dataclass()
class DeliveryMechanismData(FlexibleArgumentsDataclassMixin):
    id: int
    code: str
    name: str
    transfer_type: str
    account_type: str | None = None


@dataclasses.dataclass()
class AddRecordsResponseData(FlexibleArgumentsDataclassMixin):
    remote_id: str  # payment instruction id
    records: dict | None = None  # {"record_code": "remote_id"}
    errors: dict | None = None  # {"index": "error_message"}


class PaymentGatewayAPI(BaseAPI):
    API_KEY_SETTING_NAME = "PAYMENT_GATEWAY_API_KEY"
    API_URL_SETTING_NAME = "PAYMENT_GATEWAY_API_URL"

    class PaymentGatewayAPIError(Exception):
        pass

    API_EXCEPTION_CLASS = PaymentGatewayAPIError

    class Endpoints:
        CREATE_PAYMENT_INSTRUCTION = "payment_instructions/"
        DOWNLOAD_PAYMENT_INSTRUCTION = "payment_instructions/{remote_id}/download/"
        ABORT_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/abort/"
        CLOSE_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/close/"
        OPEN_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/open/"
        PROCESS_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/process/"
        READY_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/ready/"
        FINALIZE_PAYMENT_INSTRUCTION_STATUS = "payment_instructions/{remote_id}/finalize/"
        PAYMENT_INSTRUCTION_ADD_RECORDS = "payment_instructions/{remote_id}/add_records/"
        GET_FSPS = "fsp/"
        GET_PAYMENT_RECORDS = "payment_records/"
        GET_DELIVERY_MECHANISMS = "delivery_mechanisms/"
        GET_ACCOUNT_TYPES = "account_types/"

    def get_fsps(self) -> list[FspData]:
        url = self.get_url(self.Endpoints.GET_FSPS)
        response_data, _ = self._get(url)
        return [FspData.create_from_dict(fsp_data) for fsp_data in response_data]

    def get_delivery_mechanisms(self) -> list[DeliveryMechanismData]:
        url = self.get_url(self.Endpoints.GET_DELIVERY_MECHANISMS)
        response_data, _ = self._get(url)
        return [DeliveryMechanismData.create_from_dict(d) for d in response_data]

    def get_account_types(self) -> list[AccountTypeData]:
        url = self.get_url(self.Endpoints.GET_ACCOUNT_TYPES)
        response_data, _ = self._get(url)
        return [AccountTypeData.create_from_dict(fsp_data) for fsp_data in response_data]

    def create_payment_instruction(self, data: dict) -> PaymentInstructionData:
        url = self.get_url(self.Endpoints.CREATE_PAYMENT_INSTRUCTION)
        response_data, _ = self._post(url, data)
        return PaymentInstructionData.create_from_dict(response_data)

    def get_download_payment_instruction_url(self, remote_id: str) -> str:
        return self.get_url(self.Endpoints.DOWNLOAD_PAYMENT_INSTRUCTION.format(remote_id=remote_id))

    def change_payment_instruction_status(
        self,
        status: PaymentInstructionStatus,
        remote_id: str,
        validate_response: bool = True,
    ) -> str:
        if status.value not in [s.value for s in PaymentInstructionStatus]:
            raise self.API_EXCEPTION_CLASS(f"Can't set invalid Payment Instruction status: {status}")

        action_endpoint_map = {
            PaymentInstructionStatus.ABORTED: self.Endpoints.ABORT_PAYMENT_INSTRUCTION_STATUS,
            PaymentInstructionStatus.CLOSED: self.Endpoints.CLOSE_PAYMENT_INSTRUCTION_STATUS,
            PaymentInstructionStatus.OPEN: self.Endpoints.OPEN_PAYMENT_INSTRUCTION_STATUS,
            PaymentInstructionStatus.PROCESSED: self.Endpoints.PROCESS_PAYMENT_INSTRUCTION_STATUS,
            PaymentInstructionStatus.READY: self.Endpoints.READY_PAYMENT_INSTRUCTION_STATUS,
            PaymentInstructionStatus.FINALIZED: self.Endpoints.FINALIZE_PAYMENT_INSTRUCTION_STATUS,
        }
        url = self.get_url(action_endpoint_map[status].format(remote_id=remote_id))
        response_data, _ = self._post(
            url,
            validate_response=validate_response,
        )

        return response_data.get("status", "")

    def add_records_to_payment_instruction(
        self,
        payment_records: list[Payment],
        remote_id: str,
        validate_response: bool = True,
    ) -> AddRecordsResponseData:
        serializer = PaymentSerializer(payment_records, many=True)
        url = self.get_url(self.Endpoints.PAYMENT_INSTRUCTION_ADD_RECORDS.format(remote_id=remote_id))
        response_data, _ = self._post(
            url,
            serializer.data,
            validate_response=validate_response,
        )
        return AddRecordsResponseData.create_from_dict(response_data)

    def get_records_for_payment_instruction(self, payment_instruction_remote_id: str) -> list[PaymentRecordData]:
        url = self.get_url(f"{self.Endpoints.GET_PAYMENT_RECORDS}?parent__remote_id={payment_instruction_remote_id}")
        response_data, _ = self._get(url)
        return [PaymentRecordData.create_from_dict(record_data) for record_data in response_data]

    def get_record(self, payment_id: str) -> PaymentRecordData | None:
        url = self.get_url(f"{self.Endpoints.GET_PAYMENT_RECORDS}?remote_id={payment_id}")
        response_data, _ = self._get(url)
        return PaymentRecordData.create_from_dict(response_data[0]) if response_data else None


class PaymentGatewayService:
    ADD_RECORDS_CHUNK_SIZE = 200
    SYNC_RECORDS_CHUNK_SIZE = 500
    PENDING_UPDATE_PAYMENT_STATUSES = [
        Payment.STATUS_PENDING,
        Payment.STATUS_SENT_TO_PG,
        Payment.STATUS_SENT_TO_FSP,
    ]

    def __init__(self, user_id: str | None = None) -> None:
        self.api = PaymentGatewayAPI()
        # Resolve the acting user once; every activity-log write on this service reuses it. user_id is
        # None for system-initiated runs (periodic sync), so self.user stays None and logs are unattributed.
        self.user_id = user_id
        self.user = User.objects.filter(pk=user_id).first() if user_id else None

    @staticmethod
    def _ensure_currency_is_active(payment_list: PaymentList) -> None:
        # Only outgoing calls are guarded: sync_records must still bring home the statuses of payments sent earlier.
        if reason := inactive_currency_reason(payment_list):
            raise ValueError(reason)

    def _mark_reconciled(self, payment_list: PaymentList, old_payment_list: PaymentList) -> None:
        if payment_list.is_instruction_managed or payment_list.payment_plan is None:
            flow = PaymentListFlow(payment_list)
            flow.status_finished()
            payment_list.save()
            log_payment_list_change(payment_list, old_payment_list, self.user_id)
            return
        PaymentPlanService(payment_list.payment_plan).sync_finished(self.user_id)

    def create_payment_instructions(self, payment_list: PaymentList, user_email: str) -> None:
        if payment_list.is_payment_gateway:
            self._ensure_currency_is_active(payment_list)
            for split in payment_list.splits.filter(sent_to_payment_gateway=False).order_by("order"):
                data = PaymentInstructionFromSplitSerializer(split, context={"user_email": user_email}).data
                response = self.api.create_payment_instruction(data)
                if response.remote_id != str(split.id):
                    raise ValueError(f"Mismatch with remote object: {response}, _object_id: {split.id}")
                status = response.status
                if status == PaymentInstructionStatus.DRAFT.value:
                    self.api.change_payment_instruction_status(
                        status=PaymentInstructionStatus.OPEN,
                        remote_id=response.remote_id,
                    )

    def change_payment_instruction_status(
        self,
        new_status: PaymentInstructionStatus,
        obj: PaymentListSplit,
        validate_response: bool = True,
    ) -> str | None:
        if obj.payment_list.is_payment_gateway:
            response_status = self.api.change_payment_instruction_status(
                new_status, obj.id, validate_response=validate_response
            )
            if validate_response and new_status.value != response_status:
                raise ValueError(f"Mismatch with: {new_status.value} != {response_status}")
            return response_status
        return None

    def _handle_pg_errors(self, response: AddRecordsResponseData, payments: list[Payment]) -> None:
        old_payments = [cast("Payment", copy_model_object(payment)) for payment in payments]
        for idx, payment in enumerate(payments):
            payment.status = Payment.STATUS_ERROR
            payment.reason_for_unsuccessful_payment = response.errors.get(str(idx), "")
        Payment.objects.bulk_update(payments, ["status", "reason_for_unsuccessful_payment"])
        bulk_log_payment_changes(list(zip(old_payments, payments, strict=True)), self.user)

    def _handle_pg_success(self, response: AddRecordsResponseData, payments: list[Payment]) -> None:
        old_payments = [cast("Payment", copy_model_object(payment)) for payment in payments]
        for payment in payments:
            payment.status = Payment.STATUS_SENT_TO_PG
            payment.sent_to_fsp_date = timezone.now()
        Payment.objects.bulk_update(payments, ["status", "sent_to_fsp_date"])
        bulk_log_payment_changes(list(zip(old_payments, payments, strict=True)), self.user)

    def _add_records_to_container(self, payments: QuerySet[Payment], container: PaymentListSplit) -> None:
        add_records_error = None
        for payments_chunk in chunks(payments, self.ADD_RECORDS_CHUNK_SIZE):
            response = self.api.add_records_to_payment_instruction(payments_chunk, container.id, validate_response=True)
            if response.errors:
                add_records_error = response.errors
                self._handle_pg_errors(response, payments_chunk)
            else:
                self._handle_pg_success(response, payments_chunk)

        if add_records_error:
            logger.error(f"Sent to Payment Gateway add records error: {add_records_error}")
        elif payments:
            container.sent_to_payment_gateway = True
            container.save(update_fields=["sent_to_payment_gateway"])
            self.change_payment_instruction_status(PaymentInstructionStatus.CLOSED, container)
            self.change_payment_instruction_status(PaymentInstructionStatus.READY, container)

    def add_records_to_payment_instructions(
        self, payment_list: PaymentList, id_filters: list[str] | None = None
    ) -> None:
        if id_filters is None:
            id_filters = []

        if payment_list.is_payment_gateway:
            self._ensure_currency_is_active(payment_list)
            for split in payment_list.splits.filter(sent_to_payment_gateway=False).all().order_by("order"):
                payments_qs = (
                    split.split_payment_items.eligible()
                    .select_related("currency")
                    .filter(status__in=[Payment.STATUS_PENDING, Payment.STATUS_ERROR])
                )
                if id_filters:
                    # filter by id to add missing records to payment instructions
                    payments_qs = payments_qs.filter(id__in=id_filters)
                self._add_records_to_container(payments_qs.order_by("unicef_id"), split)

    @staticmethod
    def _resolve_fsp(
        fsp_data: FspData,
        payment_gateway_id: str,
        fsps_by_pg_id: dict[str | None, FinancialServiceProvider],
        fsps_by_vendor_number: dict[str, FinancialServiceProvider],
    ) -> tuple[FinancialServiceProvider, bool]:
        if fsp := fsps_by_pg_id.get(payment_gateway_id):
            return fsp, False

        if not fsp_data.vendor_number:
            raise ValueError(f"Payment Gateway FSP {fsp_data.name} is missing vendor_number")

        if fsp := fsps_by_vendor_number.get(fsp_data.vendor_number):
            if fsp.payment_gateway_id and fsp.payment_gateway_id != payment_gateway_id:
                raise ValueError(
                    f"FSP {fsp.name} already has a different payment_gateway_id: "
                    f"{fsp.payment_gateway_id} != {payment_gateway_id}"
                )
            return fsp, False

        return (
            FinancialServiceProvider(
                communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
            ),
            True,
        )

    def sync_fsps(self) -> None:
        fsps_data = self.api.get_fsps()

        all_pg_ids = [str(fsp_data.id) for fsp_data in fsps_data]
        all_vendor_numbers = [fsp_data.vendor_number for fsp_data in fsps_data if fsp_data.vendor_number]
        all_dm_pg_ids = {str(config.delivery_mechanism) for fsp_data in fsps_data for config in fsp_data.configs}

        fsps_by_pg_id = {
            fsp.payment_gateway_id: fsp
            for fsp in FinancialServiceProvider.objects.filter(payment_gateway_id__in=all_pg_ids)
        }
        fsps_by_vendor_number = {
            fsp.vision_vendor_number: fsp
            for fsp in FinancialServiceProvider.objects.filter(vision_vendor_number__in=all_vendor_numbers)
        }
        delivery_mechanisms_by_pg_id = {
            dm.payment_gateway_id: dm for dm in DeliveryMechanism.objects.filter(payment_gateway_id__in=all_dm_pg_ids)
        }

        fsps_to_create = []
        fsps_to_update = []
        fsp_sync_items = []
        sync_time = timezone.now()

        for fsp_data in fsps_data:
            payment_gateway_id = str(fsp_data.id)
            fsp, created = self._resolve_fsp(
                fsp_data,
                payment_gateway_id,
                fsps_by_pg_id,
                fsps_by_vendor_number,
            )

            data_transfer_configuration = [dataclasses.asdict(config) for config in fsp_data.configs]  # type: ignore
            changed = (
                fsp.payment_gateway_id != payment_gateway_id
                or fsp.vision_vendor_number != fsp_data.vendor_number
                or fsp.name != fsp_data.name
                or fsp.data_transfer_configuration != data_transfer_configuration
            )

            fsp.payment_gateway_id = payment_gateway_id
            fsp.vision_vendor_number = fsp_data.vendor_number
            fsp.name = fsp_data.name
            fsp.data_transfer_configuration = data_transfer_configuration

            if created:
                fsps_to_create.append(fsp)
            elif changed:
                fsp.updated_at = sync_time
                fsps_to_update.append(fsp)
            fsp_sync_items.append((fsp_data, fsp))

        with transaction.atomic():
            FinancialServiceProvider.objects.bulk_create(fsps_to_create)
            FinancialServiceProvider.objects.bulk_update(
                fsps_to_update,
                [
                    "payment_gateway_id",
                    "vision_vendor_number",
                    "name",
                    "data_transfer_configuration",
                    "updated_at",
                ],
            )

            for fsp_data, fsp in fsp_sync_items:
                if delivery_mechanisms_pg_ids := {str(config.delivery_mechanism) for config in fsp_data.configs}:
                    fsp.delivery_mechanisms.set(
                        [
                            delivery_mechanisms_by_pg_id[pg_id]
                            for pg_id in delivery_mechanisms_pg_ids
                            if pg_id in delivery_mechanisms_by_pg_id
                        ]
                    )

                # get last config for dm which doesn't have country assigned
                dm_required_fields = {}
                for config in fsp_data.configs:
                    if not config.country:
                        dm_required_fields[str(config.delivery_mechanism)] = config.required_fields

                for dm_id, required_fields in dm_required_fields.items():
                    DeliveryMechanismConfig.objects.update_or_create(
                        delivery_mechanism=delivery_mechanisms_by_pg_id[dm_id],
                        fsp=fsp,
                        country=None,  # TODO create config for each country in configs data?
                        defaults={"required_fields": required_fields},
                    )

                    for required_field in required_fields:
                        FspNameMapping.objects.get_or_create(
                            external_name=required_field,
                            fsp=fsp,
                            defaults={
                                "hope_name": required_field,
                                "source": FspNameMapping.SourceModel.ACCOUNT,
                            },
                        )

    def sync_account_types(self) -> None:
        account_types_data = self.api.get_account_types()
        for account_type_data in account_types_data:
            AccountType.objects.update_or_create(
                payment_gateway_id=account_type_data.id,
                defaults={
                    "key": account_type_data.key,
                    "label": account_type_data.label,
                    "unique_fields": account_type_data.unique_fields or [],
                },
            )

    @staticmethod
    def _payment_records_by_remote_id(
        payment_records: list[PaymentRecordData],
    ) -> dict[str, PaymentRecordData]:
        records_by_remote_id = {}
        for payment_record in payment_records:
            records_by_remote_id.setdefault(payment_record.remote_id, payment_record)
        return records_by_remote_id

    @staticmethod
    def update_payment(  # noqa: PLR0913
        *,
        payment: Payment,
        payment_records_by_remote_id: dict[str, PaymentRecordData],
        container: PaymentListSplit,
        payment_list: PaymentList,
        exchange_rate: Decimal | float | None,
        log_pairs: "list[tuple[Payment, Payment]]",
    ) -> tuple[str, ...] | None:
        matching_pg_payment = payment_records_by_remote_id.get(str(payment.id))
        if matching_pg_payment is None:
            logger.warning(f"Payment {payment.id} for Payment Instruction {container.id} not found in Payment Gateway")
            return None

        old_payment = cast("Payment", copy_model_object(payment))
        payment.status = matching_pg_payment.get_hope_status(payment.entitlement_quantity)  # type: ignore[arg-type]
        payment.status_date = now()
        payment.fsp_auth_code = matching_pg_payment.auth_code
        payment.reason_for_unsuccessful_payment = matching_pg_payment.message
        update_fields = [
            "status",
            "status_date",
            "fsp_auth_code",
            "reason_for_unsuccessful_payment",
        ]

        delivered_quantity = matching_pg_payment.payout_amount
        delivery_date = matching_pg_payment.payout_date
        if payment.status in [
            Payment.STATUS_DISTRIBUTION_SUCCESS,
            Payment.STATUS_DISTRIBUTION_PARTIAL,
            Payment.STATUS_NOT_DISTRIBUTED,
        ]:
            if payment.status == Payment.STATUS_NOT_DISTRIBUTED and delivered_quantity is None:  # pragma no cover
                delivered_quantity = 0
                delivery_date = None

            update_fields.extend(["delivered_quantity", "delivered_quantity_usd", "delivery_date"])
            payment.delivery_date = to_utc_midnight(delivery_date) if delivery_date else None
            payment.delivered_quantity = to_decimal(delivered_quantity)
            payment.delivered_quantity_usd = get_quantity_in_usd(
                amount=payment.delivered_quantity,
                currency=payment_list.currency,
                exchange_rate=exchange_rate,
                currency_exchange_date=payment_list.currency_exchange_date,
            )

        log_pairs.append((old_payment, payment))
        return tuple(update_fields)

    @classmethod
    def _bulk_update_payments(cls, payments_by_update_fields: dict[tuple[str, ...], list[Payment]]) -> None:
        # Sorted, because two syncs of the same payment list that go in opposite order could deadlock.
        for update_fields, payments in sorted(payments_by_update_fields.items()):
            Payment.signature_manager.bulk_update_with_signature(
                payments,
                update_fields,
                batch_size=cls.SYNC_RECORDS_CHUNK_SIZE,
            )

    def _save_synced_payments(
        self,
        payments_by_update_fields: dict[tuple[str, ...], list[Payment]],
        log_pairs: "list[tuple[Payment, Payment]]",
    ) -> None:
        # Only a payment that is or was delivered changes the total of its household.
        household_ids = {
            payment.household_id
            for old_payment, payment in log_pairs
            if old_payment.status in Payment.DELIVERED_STATUSES or payment.status in Payment.DELIVERED_STATUSES
        }
        # In one transaction, because the periodic sync doesn't come back to delivered payments to fix a missed total.
        with transaction.atomic():
            self._bulk_update_payments(payments_by_update_fields)
            handle_total_cash_in_specific_households(list(household_ids))

    def sync_records(self) -> None:
        payment_lists = (
            PaymentList.objects.annotate(
                has_eligible_payments=Exists(Payment.objects.eligible().filter(parent_id=OuterRef("pk"))),
            )
            .select_related("payment_plan__currency", "payment_plan__financial_service_provider")
            .prefetch_related(
                "splits",
                Prefetch(
                    "payment_items",
                    queryset=Payment.objects.eligible()
                    .filter(status__in=self.PENDING_UPDATE_PAYMENT_STATUSES)
                    .order_by("unicef_id")
                    .select_related("household_snapshot", "delivery_type", "currency"),
                    to_attr="eligible_pending_payments",
                ),
            )
            .filter(
                Exists(PaymentListSplit.objects.filter(payment_list=OuterRef("pk"), sent_to_payment_gateway=True)),
                Q(payment_plan__use_payment_gateway=True)
                | Q(
                    payment_plan__financial_service_provider__communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API
                ),
                status=PaymentList.Status.ACCEPTED,
                payment_plan__financial_service_provider__isnull=False,
            )
        )

        for payment_list in payment_lists:
            exchange_rate = payment_list.exchange_rate
            has_eligible_payments: bool = payment_list.__dict__.pop("has_eligible_payments")
            pending_payments: list[Payment] = payment_list.__dict__.pop("eligible_pending_payments", [])
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            payment_log_pairs: list = []

            if (not has_eligible_payments or pending_payments) and payment_list.is_payment_gateway:
                payment_instructions = [split for split in payment_list.splits.all() if split.sent_to_payment_gateway]
                pending_payments_by_split: dict[Any, list[Payment]] = {}
                payments_by_update_fields: dict[tuple[str, ...], list[Payment]] = {}
                for payment in pending_payments:
                    pending_payments_by_split.setdefault(payment.parent_split_id, []).append(payment)

                for instruction in payment_instructions:
                    instruction_payments = pending_payments_by_split.get(instruction.id, [])
                    if instruction_payments:
                        pg_payment_records = self.api.get_records_for_payment_instruction(instruction.id)
                        payment_records_by_remote_id = self._payment_records_by_remote_id(pg_payment_records)
                        for payment in instruction_payments:
                            update_fields = self.update_payment(
                                payment=payment,
                                payment_records_by_remote_id=payment_records_by_remote_id,
                                container=instruction,
                                payment_list=payment_list,
                                exchange_rate=exchange_rate,
                                log_pairs=payment_log_pairs,
                            )
                            if update_fields:
                                payments_by_update_fields.setdefault(update_fields, []).append(payment)

                self._save_synced_payments(payments_by_update_fields, payment_log_pairs)
                bulk_log_payment_changes(payment_log_pairs, self.user)
                payment_list.update_money_fields()
                if has_eligible_payments and all(
                    payment.status not in Payment.PENDING_STATUSES for payment in pending_payments
                ):
                    self._mark_reconciled(payment_list, old_payment_list)
                    for instruction in payment_instructions:
                        self.change_payment_instruction_status(PaymentInstructionStatus.FINALIZED, instruction)

    def sync_record(self, payment: Payment) -> None:
        payment_list = payment.parent
        if not payment_list.is_payment_gateway:
            return  # pragma: no cover

        old_payment_list = cast("PaymentList", copy_model_object(payment_list))
        pg_payment_record = self.api.get_record(payment.id)
        if pg_payment_record:
            payment_log_pairs: list = []
            update_fields = self.update_payment(
                payment=payment,
                payment_records_by_remote_id={pg_payment_record.remote_id: pg_payment_record},
                container=payment.parent_split,  # type: ignore[arg-type]
                payment_list=payment_list,
                exchange_rate=payment_list.exchange_rate,
                log_pairs=payment_log_pairs,
            )
            if update_fields:
                self._save_synced_payments({update_fields: [payment]}, payment_log_pairs)
            bulk_log_payment_changes(payment_log_pairs, self.user)
            payment_list.update_money_fields()

            if payment_list.is_reconciled:
                self._mark_reconciled(payment_list, old_payment_list)
                for instruction in payment_list.splits.filter(sent_to_payment_gateway=True):
                    self.change_payment_instruction_status(
                        PaymentInstructionStatus.FINALIZED,
                        instruction,
                        validate_response=False,
                    )

    def sync_payment_list(self, payment_list: PaymentList) -> None:
        exchange_rate = payment_list.exchange_rate
        old_payment_list = cast("PaymentList", copy_model_object(payment_list))

        if not payment_list.is_payment_gateway:
            return  # pragma: no cover

        payment_instructions = payment_list.splits.filter(sent_to_payment_gateway=True)
        # Flush logs per instruction so only one split's payments (with their household_snapshot) are
        # referenced at a time, matching the pre-logging per-split GC profile.
        for instruction in payment_instructions:
            payments = (
                instruction.split_payment_items.eligible()
                .order_by("unicef_id")
                .select_related("household_snapshot", "delivery_type", "currency")
            )
            pg_payment_records = self.api.get_records_for_payment_instruction(instruction.id)
            payment_records_by_remote_id = self._payment_records_by_remote_id(pg_payment_records)
            instruction_log_pairs: list = []
            payments_by_update_fields: dict[tuple[str, ...], list[Payment]] = {}
            for payment in payments:
                update_fields = self.update_payment(
                    payment=payment,
                    payment_records_by_remote_id=payment_records_by_remote_id,
                    container=instruction,
                    payment_list=payment_list,
                    exchange_rate=exchange_rate,
                    log_pairs=instruction_log_pairs,
                )
                if update_fields:
                    payments_by_update_fields.setdefault(update_fields, []).append(payment)
            self._save_synced_payments(payments_by_update_fields, instruction_log_pairs)
            bulk_log_payment_changes(instruction_log_pairs, self.user)

        payment_list.update_money_fields()
        if payment_list.is_reconciled:
            self._mark_reconciled(payment_list, old_payment_list)
            for instruction in payment_instructions:
                self.change_payment_instruction_status(
                    PaymentInstructionStatus.FINALIZED,
                    instruction,
                    validate_response=False,
                )

    def sync_delivery_mechanisms(self) -> None:
        delivery_mechanisms: list[DeliveryMechanismData] = self.api.get_delivery_mechanisms()
        dm_account_types = [dm.account_type for dm in delivery_mechanisms if dm.account_type]

        account_types = AccountType.objects.filter(payment_gateway_id__in=dm_account_types).only(
            "id", "payment_gateway_id"
        )
        account_type_map = {str(account_type.payment_gateway_id): account_type for account_type in account_types}
        delivery_mechanism_objects = [
            DeliveryMechanism(
                payment_gateway_id=str(dm.id),
                code=dm.code,
                name=dm.name,
                transfer_type=dm.transfer_type,
                is_active=True,
                account_type=account_type_map.get(str(dm.account_type)) if dm.account_type else None,
            )
            for dm in delivery_mechanisms
        ]
        DeliveryMechanism.objects.bulk_create(
            delivery_mechanism_objects,
            update_conflicts=True,
            update_fields=["code", "name", "transfer_type", "is_active", "account_type", "updated_at"],
            unique_fields=["payment_gateway_id"],
        )

    def add_missing_records_to_payment_instructions(self, payment_list: PaymentList) -> None:
        record_ids: list[str] = []
        for payment in payment_list.eligible_payments.all():
            pg_payment_record = self.api.get_record(payment.id)
            if not pg_payment_record:
                record_ids.append(str(payment.pk))

        if record_ids:
            self.add_records_to_payment_instructions(payment_list, record_ids)
