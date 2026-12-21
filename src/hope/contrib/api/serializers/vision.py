from typing import Any

from rest_framework import serializers

from hope.apps.core.utils import to_camel_case
from hope.contrib.vision.models import FundsCommitmentItem

VISION_CALLBACK_FIELD_OVERRIDES = {
    "vision_payplanSno": "vision_payplan_sno",
    "vision_payplan_sno": "vision_payplanSno",
    "fc_numbers": "fc_numbers",
}


def vision_callback_external_field_name(field_name: str) -> str:
    return VISION_CALLBACK_FIELD_OVERRIDES.get(field_name, to_camel_case(field_name))


class FundsCommitmentItemSerializer(serializers.ModelSerializer):
    business_area = serializers.CharField(source="office.slug", read_only=True, allow_null=True)

    class Meta:
        model = FundsCommitmentItem
        fields = [
            "wbs_element",
            "grant_number",
            "currency_code",
            "commitment_amount_local",
            "commitment_amount_usd",
            "total_open_amount_local",
            "total_open_amount_usd",
            "business_area",
            "rec_serial_number",
            "funds_commitment_item",
            "sponsor",
            "sponsor_name",
        ]


class FundsCommitmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    funds_commitment_number = serializers.CharField()
    vendor_id = serializers.CharField(read_only=True, allow_null=True)
    posting_date = serializers.DateField(read_only=True, allow_null=True)
    document_reference = serializers.CharField(read_only=True, allow_null=True)
    fc_status = serializers.CharField(read_only=True, allow_null=True)
    total_amount_usd = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        read_only=True,
        allow_null=True,
    )
    total_amount_local = serializers.DecimalField(
        max_digits=15,
        decimal_places=2,
        read_only=True,
        allow_null=True,
    )
    currency = serializers.CharField(read_only=True, allow_null=True)
    funds_commitment_items = FundsCommitmentItemSerializer(many=True)


class PaymentPlanCallbackRequestSerializer(serializers.Serializer):
    message_id = serializers.CharField(required=False, allow_blank=True)
    payplan_sno = serializers.CharField()
    vision_payplan_sno = serializers.CharField(required=False, allow_blank=True)
    status = serializers.CharField(required=False, allow_blank=True)
    fc_numbers = serializers.ListField(
        child=serializers.CharField(max_length=10),
        required=False,
        default=list,
    )

    def to_internal_value(self, data: dict) -> dict[str, Any]:
        field_names: tuple[str, ...] = tuple(self.fields.keys())
        fc_numbers = data.get("fc_numbers")
        if fc_numbers is None or fc_numbers == "":
            fc_numbers = []
        return super().to_internal_value(
            {
                field_name: fc_numbers
                if field_name == "fc_numbers"
                else data.get(vision_callback_external_field_name(field_name), "")
                for field_name in field_names
            }
        )

    def initial_value(self, field_name: str) -> Any:
        return self.initial_data.get(vision_callback_external_field_name(field_name), "")

    @property
    def initial_message_id(self) -> str:
        return self.initial_value("message_id")

    @property
    def initial_payplan_sno(self) -> str:
        return self.initial_value("payplan_sno")

    @property
    def validated_payplan_sno(self) -> str:
        return self.validated_data.get("payplan_sno", "")

    @property
    def validated_vision_payplan_sno(self) -> str:
        return self.validated_data.get("vision_payplan_sno", "")

    @property
    def external_payload(self) -> dict[str, Any]:
        return dict(self.initial_data)

    def ack_payload(self, status: str, *, message: str) -> dict[str, Any]:
        validated_data = getattr(self, "_validated_data", {})
        return {
            "status": status,
            "message_id": validated_data.get("message_id") or self.initial_message_id,
            "payplan_sno": validated_data.get("payplan_sno") or self.initial_payplan_sno,
            "message": message,
        }


class PaymentPlanCallbackAckSerializer(serializers.Serializer):
    status = serializers.CharField()
    message_id = serializers.CharField(allow_blank=True)
    payplan_sno = serializers.CharField(allow_blank=True)
    message = serializers.CharField()

    def to_representation(self, instance: Any) -> dict[str, Any]:
        data = super().to_representation(instance)
        return {vision_callback_external_field_name(field_name): value for field_name, value in data.items()}


class PaymentPlanPayloadSerializer(serializers.Serializer):
    business_area = serializers.SerializerMethodField()
    vendor_number = serializers.CharField(source="financial_service_provider.vision_vendor_number")
    payplan_sno = serializers.CharField(source="unicef_id")
    payplan_desc = serializers.CharField(source="name")
    currency = serializers.CharField(source="currency.vision_code")
    auth_amt = serializers.CharField(source="total_entitled_quantity")
    auth_amt_usd = serializers.CharField(source="total_entitled_quantity_usd")
    exchange_rate = serializers.DecimalField(max_digits=15, decimal_places=8, allow_null=True)
    head_vendor = serializers.CharField(source="financial_service_provider.name")
    gl_code = serializers.SerializerMethodField()

    def get_business_area(self, instance: Any) -> str:
        business_area = instance.business_area
        parent_business_area = business_area.parent
        if parent_business_area is not None and parent_business_area.is_split:
            return parent_business_area.code
        return business_area.code

    def get_gl_code(self, instance: Any) -> str:
        payee_type = instance.program_cycle.program.data_collecting_type.payee_type
        gl_code: str = payee_type.gl_code if payee_type is not None else ""
        return {"7700410": "FAM", "7700430": "INC"}.get(gl_code, "")

    def to_representation(self, instance: Any) -> dict[str, Any]:
        data = super().to_representation(instance)
        return {to_camel_case(k): v for k, v in data.items()}
