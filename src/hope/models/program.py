from decimal import Decimal
import secrets
import string
from typing import Any, Collection, Self

from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxLengthValidator,
    MinLengthValidator,
    MinValueValidator,
    ProhibitNullCharactersValidator,
)
from django.db import models
from django.db.models import Q, QuerySet, Value
from django.db.models.constraints import UniqueConstraint
from django.db.models.functions import Concat
from django.utils.translation import gettext_lazy as _
from model_utils.models import SoftDeletableModel
from strategy_field.fields import StrategyField

from hope.apps.activity_log.utils import create_mapping_dict
from hope.apps.household.const import NON_BENEFICIARY
from hope.apps.program.collision_detectors import NoopCollisionDetector, collision_detectors_registry
from hope.apps.program.validators import get_payee_configuration_errors
from hope.apps.utils.validators import DoubleSpaceValidator, StartEndSpaceValidator
from hope.models.beneficiary_group import BeneficiaryGroup
from hope.models.data_collecting_type import DataCollectingType
from hope.models.household import Household
from hope.models.payment import Payment
from hope.models.payment_list import PaymentList
from hope.models.payment_plan_purpose import PaymentPlanPurpose
from hope.models.sanction_list import SanctionList
from hope.models.utils import (
    AbstractSyncable,
    AdminUrlMixin,
    ConcurrencyModel,
    LongNameIndex,
    SoftDeletableIsVisibleManager,
    TimeStampedUUIDModel,
)


class ProgramQuerySet(QuerySet):
    UNICEF_ID_ANNOTATION = "annotated_unicef_id"

    def with_unicef_id(self) -> "ProgramQuerySet":
        return self.annotate(**{self.UNICEF_ID_ANNOTATION: Concat("business_area__slug", Value("-"), "code")})

    def get_by_unicef_id(self, unicef_id: str) -> "Program":
        try:
            return self.with_unicef_id().get(**{self.UNICEF_ID_ANNOTATION: unicef_id})
        except Program.DoesNotExist:
            raise Program.DoesNotExist(f"Program matching unicef_id '{unicef_id}' does not exist.") from None


class ProgramManager(SoftDeletableIsVisibleManager.from_queryset(ProgramQuerySet)):
    pass


def get_status_choices() -> tuple:
    return Program.STATUS_CHOICE


def get_frequency_of_payments_choices() -> tuple:
    return Program.FREQUENCY_OF_PAYMENTS_CHOICE


def get_sector_choices() -> tuple:
    return Program.SECTOR_CHOICE


def get_scope_choices() -> tuple:
    return Program.SCOPE_CHOICE


def get_partner_access_choices() -> tuple:
    return Program.PARTNER_ACCESS_CHOICE


class Program(
    SoftDeletableModel,
    TimeStampedUUIDModel,
    AbstractSyncable,
    ConcurrencyModel,
    AdminUrlMixin,
):
    ACTIVITY_LOG_MAPPING = create_mapping_dict(
        [
            "name",
            "status",
            "start_date",
            "end_date",
            "description",
            "business_area",
            "budget",
            "frequency_of_payments",
            "sector",
            "scope",
            "cash_plus",
            "population_goal",
            "administrative_areas_of_implementation",
            "partner_access",
        ],
        {"admin_areas_log": "admin_areas"},
    )
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    FINISHED = "FINISHED"
    STATUS_CHOICE = (
        (ACTIVE, _("Active")),
        (DRAFT, _("Draft")),
        (FINISHED, _("Finished")),
    )

    REGULAR = "REGULAR"
    ONE_OFF = "ONE_OFF"

    FREQUENCY_OF_PAYMENTS_CHOICE = (
        (ONE_OFF, _("One-off")),
        (REGULAR, _("Regular")),
    )

    CHILD_PROTECTION = "CHILD_PROTECTION"
    EDUCATION = "EDUCATION"
    HEALTH = "HEALTH"
    MULTI_PURPOSE = "MULTI_PURPOSE"
    NUTRITION = "NUTRITION"
    SOCIAL_POLICY = "SOCIAL_POLICY"
    WASH = "WASH"

    SECTOR_CHOICE = (
        (CHILD_PROTECTION, _("Child Protection")),
        (EDUCATION, _("Education")),
        (HEALTH, _("Health")),
        (MULTI_PURPOSE, _("Multi Purpose")),
        (NUTRITION, _("Nutrition")),
        (SOCIAL_POLICY, _("Social Policy")),
        (WASH, _("WASH")),
    )

    SCOPE_FOR_PARTNERS = "FOR_PARTNERS"
    SCOPE_UNICEF = "UNICEF"

    SCOPE_CHOICE = (
        (SCOPE_FOR_PARTNERS, _("For partners")),
        (SCOPE_UNICEF, _("Unicef")),
    )

    ALL_PARTNERS_ACCESS = "ALL_PARTNERS_ACCESS"
    NONE_PARTNERS_ACCESS = "NONE_PARTNERS_ACCESS"
    SELECTED_PARTNERS_ACCESS = "SELECTED_PARTNERS_ACCESS"

    PARTNER_ACCESS_CHOICE = (
        (ALL_PARTNERS_ACCESS, _("All partners access")),
        (NONE_PARTNERS_ACCESS, _("None partners access")),
        (SELECTED_PARTNERS_ACCESS, _("Selected partners access")),
    )

    data_collecting_type = models.ForeignKey(
        "core.DataCollectingType",
        related_name="programs",
        on_delete=models.PROTECT,
        help_text="Program data collecting type",
    )
    beneficiary_group = models.ForeignKey(
        BeneficiaryGroup,
        on_delete=models.PROTECT,
        related_name="programs",
        verbose_name="Payee Label",
        help_text="Program payee label",
    )
    business_area = models.ForeignKey("core.BusinessArea", on_delete=models.CASCADE, help_text="Business area")
    admin_areas = models.ManyToManyField("geo.Area", related_name="programs", blank=True, help_text="Admin areas")
    name = models.CharField(
        max_length=255,
        validators=[
            MinLengthValidator(3),
            MaxLengthValidator(255),
            DoubleSpaceValidator,
            StartEndSpaceValidator,
            ProhibitNullCharactersValidator(),
        ],
        help_text="Program name",
        db_collation="und-ci-det",
    )
    code = models.CharField(max_length=4, help_text="Program code")
    status = models.CharField(max_length=10, choices=get_status_choices, help_text="Program status")
    description = models.CharField(
        blank=True,
        max_length=255,
        validators=[MinLengthValidator(3), MaxLengthValidator(255)],
        help_text="Program description",
    )
    start_date = models.DateField(help_text="Program start date")
    end_date = models.DateField(null=True, blank=True, help_text="Program end date")
    sector = models.CharField(max_length=50, choices=get_sector_choices, help_text="Program sector")
    budget = models.DecimalField(
        decimal_places=2,
        max_digits=11,
        validators=[MinValueValidator(Decimal("0.00"))],
        help_text="Program budget",
    )
    frequency_of_payments = models.CharField(
        max_length=50,
        choices=get_frequency_of_payments_choices,
        help_text="Program frequency of payments",
    )
    scope = models.CharField(
        blank=True,
        null=True,
        max_length=50,
        choices=get_scope_choices,
        help_text="Program scope",
    )

    partner_access = models.CharField(
        max_length=50,
        choices=get_partner_access_choices,
        default=SELECTED_PARTNERS_ACCESS,
        help_text="Program partner access",
    )
    cash_plus = models.BooleanField(help_text="Program cash+")
    population_goal = models.PositiveIntegerField(help_text="Program population goal")
    administrative_areas_of_implementation = models.CharField(
        max_length=255,
        blank=True,
        validators=[MinLengthValidator(3), MaxLengthValidator(255)],
        help_text="Program administrative area of implementation",
    )
    biometric_deduplication_enabled = models.BooleanField(
        default=False, help_text="Enable Deduplication of Face Images"
    )
    collision_detector = StrategyField(
        registry=collision_detectors_registry,
        default="hope.apps.program.collision_detectors.NoopCollisionDetector",
        help_text="Object which detects collisions",
    )
    identification_key_individual_label = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="Label for identification key used for individuals",
    )
    # System fields
    is_visible = models.BooleanField(default=True, help_text="Program is visible in UI [sys]")
    household_count = models.PositiveIntegerField(default=0, help_text="Program household count [sys]")
    individual_count = models.PositiveIntegerField(default=0, help_text="Program individual count [sys]")

    sanction_lists = models.ManyToManyField(
        SanctionList,
        blank=True,
        related_name="programs",
        help_text="Program sanction lists",
    )

    payment_plan_purposes = models.ManyToManyField(
        "payment.PaymentPlanPurpose",
        blank=True,
        related_name="programs",
        help_text="Payment plan purposes available within program",
    )

    reconciliation_window_in_days = models.PositiveIntegerField(
        default=0, help_text="Payment List reconciliation window in days"
    )
    send_reconciliation_window_expiry_notifications = models.BooleanField(
        default=False, help_text="Send Payment List reconciliation window expiry notifications"
    )

    objects: ProgramManager = ProgramManager()

    # Set on an unsaved copy so its payee configuration is validated like an edit of the original.
    copied_from: "Program | None" = None
    _saved_payee_configuration: tuple[Any, Any] | None = None

    @classmethod
    def from_db(cls, db: str | None, field_names: Collection[str], values: Collection[Any], **kwargs: Any) -> Self:
        instance = super().from_db(db, field_names, values, **kwargs)
        instance._saved_payee_configuration = (
            instance.__dict__.get("data_collecting_type_id"),
            instance.__dict__.get("beneficiary_group_id"),
        )
        return instance

    def clean(self) -> None:
        super().clean()
        if (
            self.biometric_deduplication_enabled
            and self.business_area_id
            and self.business_area.is_rdi_ingest_source_all_except_country_workspace
        ):
            raise ValidationError(
                {
                    "biometric_deduplication_enabled": _(
                        "Biometric deduplication cannot be enabled for a business area that does not ingest data "
                        "from Country Workspace."
                    )
                }
            )
        if (
            not isinstance(self.collision_detector, NoopCollisionDetector)
            and self.business_area_id
            and self.business_area.is_rdi_ingest_source_country_workspace_only
        ):
            raise ValidationError(
                {
                    "collision_detector": _(
                        "Collision detection cannot be enabled for a business area that ingests data "
                        "only from Country Workspace."
                    )
                }
            )
        if not self.data_collecting_type_id or not self.beneficiary_group_id:
            return
        is_new = self._state.adding or self.pk is None
        if is_new or (self.data_collecting_type_id, self.beneficiary_group_id) != self._saved_payee_configuration:
            previous_program = (
                self.copied_from
                if is_new
                else Program.all_objects.select_related("data_collecting_type").filter(pk=self.pk).first()
            )
            if errors := get_payee_configuration_errors(
                self.data_collecting_type, self.beneficiary_group, previous_program=previous_program
            ):
                raise ValidationError(errors)
        if self.pk and not self._state.adding and not self.payment_plan_purposes.exists():
            raise ValidationError("Program must have at least one Payment Plan Purpose.")
        if (
            self.pk
            and not self._state.adding
            and self.payment_plan_purposes.exclude(
                id__in=PaymentPlanPurpose.objects.filter(
                    Q(limit_to__isnull=True) | Q(limit_to__slug=self.business_area.slug)
                ).distinct()
            ).exists()
        ):
            raise ValidationError("All Payment Plan Purposes must be available for this program's business area.")

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.clean()
        if not self.code:
            self.code = self.generate_code()
        if self.data_collecting_type_id is None and self.data_collecting_type:
            # save the related object before saving Program
            self.data_collecting_type.save()
        super().save(*args, **kwargs)
        self._saved_payee_configuration = (self.data_collecting_type_id, self.beneficiary_group_id)

    def generate_code(self) -> str:
        code = "".join(secrets.choice(string.ascii_lowercase + string.digits + "-") for _ in range(4))
        if Program.objects.filter(business_area_id=self.business_area_id, code=code).exists():
            return self.generate_code()
        return code

    @property
    def unicef_id(self) -> str:
        return f"{self.business_area.slug}-{self.code}"

    @staticmethod
    def get_total_number_of_households_from_payments(
        qs: models.QuerySet[PaymentList],
    ) -> int:
        return (
            qs.filter(payment_items__delivered_quantity__gt=0)
            .distinct("payment_items__household__unicef_id")
            .values_list("payment_items__household__unicef_id", flat=True)
            .order_by("payment_items__household__unicef_id")
            .count()
        )

    def adjust_program_size(self) -> None:
        self.household_count = self.households.filter(withdrawn=False).count()
        self.individual_count = (
            self.individuals.filter(withdrawn=False, duplicate=False).exclude(relationship=NON_BENEFICIARY).count()
        )

    @property
    def households_with_payments_in_program(self) -> QuerySet:
        # for now all Payments or maybe can filter just status__in=Payment.DELIVERED_STATUSES
        household_ids = (
            Payment.objects.filter(program=self)
            .exclude(conflicted=True, excluded=True)
            .values_list("household_id", flat=True)
            .distinct()
        )

        return Household.objects.filter(id__in=household_ids, program=self)

    @property
    def admin_areas_log(self) -> str:
        return ", ".join(str(area) for area in self.admin_areas.all())

    @property
    def is_social_worker_program(self) -> bool:
        return self.data_collecting_type.type == DataCollectingType.Type.SOCIAL

    @property
    def screen_beneficiary(self) -> bool:
        """Return if program will be screened against the sanction lists.

        :return:
        """
        return self.sanction_lists.exists()

    class Meta:
        app_label = "program"
        ordering = ("id",)
        indexes = [
            LongNameIndex(fields=["created_at"], name="program_program_created_at_0fb0bad5"),
            LongNameIndex(fields=["updated_at"], name="program_program_updated_at_244df9de"),
            LongNameIndex(fields=["name"], name="program_program_name_2670ab01"),
            LongNameIndex(fields=["code"], name="program_program_code_b7abf396"),
            LongNameIndex(
                fields=["code"], opclasses=["varchar_pattern_ops"], name="program_program_code_b7abf396_like"
            ),
            LongNameIndex(fields=["status"], name="program_program_status_d116e0a6"),
            LongNameIndex(
                fields=["status"], opclasses=["varchar_pattern_ops"], name="program_program_status_d116e0a6_like"
            ),
            LongNameIndex(fields=["start_date"], name="program_program_start_date_f53642aa"),
            LongNameIndex(fields=["end_date"], name="program_program_end_date_449c52ec"),
            LongNameIndex(fields=["sector"], name="program_program_sector_2fb1058e"),
            LongNameIndex(
                fields=["sector"], opclasses=["varchar_pattern_ops"], name="program_program_sector_2fb1058e_like"
            ),
            LongNameIndex(fields=["budget"], name="program_program_budget_3757bcc6"),
        ]
        constraints = [
            UniqueConstraint(
                fields=["name", "business_area", "is_removed"],
                condition=Q(is_removed=False),
                name="unique_for_program_if_not_removed",
            ),
            UniqueConstraint(
                fields=["business_area", "code"],
                condition=Q(is_removed=False),
                name="unique_for_business_area_and_code_if_not_removed",
            ),
        ]
        permissions = [
            ("enroll_beneficiaries", "Can enroll beneficiaries"),
            ("can_bulk_upload_individual_photos", "Can bulk upload Individual photos"),
            ("reset_sync_date", "Can reset sync date"),
        ]
        verbose_name = "Programme"

    def __str__(self) -> str:
        return self.name

    def validate_unique(self, exclude: Collection[str] | None = ...) -> None:  # type: ignore
        if not self.business_area_id:
            super().validate_unique(exclude)
            return
        query = Program.objects.filter(name=self.name, business_area=self.business_area, is_removed=False)
        if query.exists() and query.first() != self:
            raise ValidationError(
                f"Program for name: {self.name} and business_area: {self.business_area.slug} already exists."
            )
        super().validate_unique(exclude)

    def is_active(self) -> bool:
        return self.status == self.ACTIVE
