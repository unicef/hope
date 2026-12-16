from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any, Iterable, Sequence, T, TypeVar, cast

from concurrency.fields import IntegerVersionField
from django import forms
from django.conf import settings
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.forms.fields import Field as FormField
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from model_utils.managers import SoftDeletableManagerMixin
from model_utils.models import UUIDModel
from mptt.managers import TreeManager
from mptt.models import MPTTModel

from hope.apps.core.utils import nested_getattr

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from hope.models import FollowUpInstruction, PaymentPlan


logger = logging.getLogger(__name__)


class ExchangeRateOwnerMixin:
    exchange_rate: Decimal | None
    exchange_rate_last_changed_on: date | None

    @property
    def currency_exchange_date(self) -> date:
        from hope.models.approval import Approval

        owner = cast("PaymentPlan | FollowUpInstruction", self)
        if owner.status in (
            owner.Status.ACCEPTED,
            owner.Status.FINISHED,
            owner.Status.READY_FOR_CLOSURE,
            owner.Status.CLOSED,
        ):
            process = owner.approval_process.first()
            if process and (approval := process.approvals.filter(type=Approval.FINANCE_RELEASE).first()):
                return approval.created_at.date()
        return timezone.now().date()

    def apply_exchange_rate(self, rate: Decimal | float, applied_on: date) -> Decimal:
        value = Decimal(str(rate))
        if not value.is_finite() or value <= 0:
            raise ValueError("An exchange rate must be positive and finite.")
        try:
            value = value.quantize(Decimal(".00000001"))
        except InvalidOperation as error:
            raise ValueError("An exchange rate must fit eight decimal places.") from error
        if value <= 0:
            raise ValueError("An exchange rate must be positive and finite.")
        if self.exchange_rate != value:
            self.exchange_rate = value
            self.exchange_rate_last_changed_on = applied_on
        return value


class LongNameIndex(models.Index):
    max_name_length = 63  # PostgreSQL NAMEDATALEN - 1


class BulkSignalsManagerMixin:
    def bulk_create(self, objs: Iterable[Any], *args: Any, **kwargs: Any) -> list[Any]:
        val = super().bulk_create(objs, *args, **kwargs)
        from hope.apps.core.signals import post_bulk_create

        post_bulk_create.send(sender=self.model, instances=objs, **kwargs)
        return val

    def bulk_update(self, objs: Iterable[Any], *args: Any, **kwargs: Any) -> int:
        val = super().bulk_update(objs, *args, **kwargs)
        from hope.apps.core.signals import post_bulk_update

        post_bulk_update.send(sender=self.model, instances=objs, **kwargs)
        return val


_M = TypeVar("_M", bound=models.Model)


class BaseManager(BulkSignalsManagerMixin, models.Manager[_M]):
    pass


class SoftDeletableManager(BulkSignalsManagerMixin, SoftDeletableManagerMixin[_M], models.Manager[_M]):
    pass


class SoftDeletableIsVisibleManager(SoftDeletableManager[_M]):
    def get_queryset(self) -> "QuerySet[_M, _M]":
        return super().get_queryset().filter(is_visible=True)


class MergedManager(BulkSignalsManagerMixin, models.Manager[_M]):
    def get_queryset(self) -> "QuerySet[_M, _M]":
        return super().get_queryset().filter(rdi_merge_status="MERGED")


class PendingManager(BulkSignalsManagerMixin, models.Manager[_M]):
    def get_queryset(self) -> "QuerySet[_M, _M]":
        return super().get_queryset().filter(rdi_merge_status="PENDING")


class SoftDeletableMergedManager(SoftDeletableManager[_M]):
    def get_queryset(self) -> "QuerySet[_M, _M]":
        return super().get_queryset().filter(rdi_merge_status="MERGED")


class SoftDeletablePendingManager(SoftDeletableManager[_M]):
    def get_queryset(self) -> "QuerySet[_M, _M]":
        return super().get_queryset().filter(rdi_merge_status="PENDING")


def get_merge_status_choices() -> tuple:
    return MergeStatusModel.STATUS_CHOICE


class MergeStatusModel(models.Model):
    PENDING = "PENDING"
    MERGED = "MERGED"
    STATUS_CHOICE = (
        (PENDING, _("Pending")),
        (MERGED, _("Merged")),
    )

    rdi_merge_status = models.CharField(max_length=10, choices=get_merge_status_choices, default=PENDING, blank=True)

    class Meta:
        abstract = True


class SoftDeletableMergeStatusModel(MergeStatusModel):
    """Default manager returns only not-removed entries.

    An abstract base class model with a ``is_removed`` field that marks entries that are not going to be used
    anymore, but are kept in db for any reason.
    """

    is_removed = models.BooleanField(default=False)
    removed_date = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True

    objects: models.Manager = SoftDeletableMergedManager(_emit_deprecation_warnings=True)  # MERGED - is_removed
    pending_objects: models.Manager = SoftDeletablePendingManager()  # PENDING - is_removed
    available_objects: models.Manager = SoftDeletableMergedManager()  # MERGED - is_removed
    all_merge_status_objects: models.Manager = SoftDeletableManager()  # MERGED + PENDING - is_removed
    all_objects: models.Manager = BaseManager()  # MERGED + PENDING + is_removed

    def delete(
        self,
        using: Any = None,
        keep_parents: bool = False,
        soft: bool = True,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[int, dict[str, int]]:
        """Soft delete object (set its ``is_removed`` field to True).

        Actually delete object if setting ``soft`` to False.
        """
        if soft:
            self.is_removed = True
            self.removed_date = timezone.now()
            self.save(using=using)
            return 1, {self._meta.label: 1}

        return models.Model.delete(self, *args, **kwargs, using=using)


class AdminUrlMixin:
    @property
    def admin_url(self) -> str:
        return reverse(
            "admin:%s_%s_change" % (self._meta.app_label, self._meta.model_name),
            args=[self.id],
        )


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TimeStampedUUIDModel(UUIDModel):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SoftDeletionTreeManager(TreeManager):
    def get_queryset(self, *args: Any, **kwargs: Any) -> "QuerySet":
        """Return queryset limited to not removed entries."""
        return (
            super(TreeManager, self)
            .get_queryset(*args, **kwargs)
            .filter(is_removed=False)
            .order_by(self.tree_id_attr, self.left_attr)
        )


class SoftDeletionTreeModel(TimeStampedUUIDModel, MPTTModel):
    is_removed = models.BooleanField(default=False)

    class Meta:
        abstract = True

    objects = SoftDeletionTreeManager()
    all_objects = BaseManager()

    def delete(  # type: ignore[override]
        self, using: Any | None = None, soft: bool = True, *args: Any, **kwargs: Any
    ) -> tuple[int, dict[str, int]] | None:
        """Soft delete object (set its ``is_removed`` field to True).

        Actually delete object if setting ``soft`` to False.
        """
        if soft:
            self.is_removed = True
            self.removed_date = timezone.now()
            self.save(using=using)
        else:
            return super().delete(*args, **kwargs, using=using)
        return None


class AbstractSyncable(models.Model):
    last_sync_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True


class ConcurrencyModel(models.Model):
    version = IntegerVersionField()

    class Meta:
        abstract = True


class UnicefIdentifiedModel(models.Model):
    unicef_id = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        super().save(*args, **kwargs)
        if self._state.adding or self.unicef_id is None:
            # due to existence of "CREATE TRIGGER" in migrations
            self.refresh_from_db(fields=["unicef_id"])


class SignatureManager(models.Manager):
    def bulk_update_with_signature(self, objs: Iterable[T], fields: Sequence[str], *args: Any, **kwargs: Any) -> int:
        for obj in objs:
            if any(field in fields for field in obj.signature_fields):
                obj.update_signature_hash()
        new_fields = set(fields)
        if "signature_hash" not in fields:
            new_fields.add("signature_hash")
        return super().bulk_update(objs, list(new_fields), *args, **kwargs)


class SignatureMixin(models.Model):
    signature_hash = models.CharField(max_length=40, blank=True, editable=False)
    signature_manager = SignatureManager()

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.update_signature_hash()
        super().save(*args, **kwargs)

    def _normalize(self, name: str, value: Any) -> Any:
        if isinstance(value, dict):
            return json.dumps(value, sort_keys=True, default=str)
        if "." in name:
            return value
        try:
            field = self.__class__._meta.get_field(name)
        except FieldDoesNotExist:
            return value
        if isinstance(field, models.DecimalField) and value is not None:
            return f"{{:.{field.decimal_places}f}}".format(value)
        return value

    def update_signature_hash(self) -> None:
        if hasattr(self, "signature_fields") and isinstance(self.signature_fields, list | tuple):
            # blake2b with digest_size=20 produces a 40-char hex digest matching the
            # signature_hash CharField(max_length=40); replaces legacy SHA-1 usage.
            hasher = hashlib.blake2b(digest_size=20)
            salt = settings.SECRET_KEY
            hasher.update(salt.encode("utf-8"))

            for field_name in self.signature_fields:
                value = nested_getattr(self, field_name, None)
                value = self._normalize(field_name, value)
                hasher.update(str(value).encode("utf-8"))
            self.signature_hash = hasher.hexdigest()
        else:
            raise ValueError("Define 'signature_fields' in class for SignatureMixin")


class InternalDataFieldModel(models.Model):
    internal_data = models.JSONField(default=dict, blank=True)

    class Meta:
        abstract = True


# Looks unused, but payment migration 0001 imports it, so removing it breaks migrations.
class HorizontalChoiceArrayField(ArrayField):
    def formfield(
        self,
        form_class: type[forms.Field] | None = None,
        choices_form_class: type[forms.ChoiceField] | None = None,
        **kwargs: Any,
    ) -> FormField | None:
        widget = FilteredSelectMultiple(self.verbose_name, False)
        defaults = {
            "form_class": forms.MultipleChoiceField,
            "widget": widget,
            "choices": self.base_field.choices,
        }
        defaults.update(kwargs)
        return super(ArrayField, self).formfield(**defaults)  # type: ignore[arg-type]
