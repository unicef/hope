import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
import hashlib
import json
import logging
from math import ceil
from typing import TYPE_CHECKING, Any, no_type_check

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from requests import RequestException
from rest_framework.exceptions import ValidationError

from hope.apps.activity_log.utils import copy_model_object, create_diff
from hope.apps.core.exchange_rates import ExchangeRates
from hope.apps.utils.external_urls import frontend_url
from hope.models import (
    FollowUpInstruction,
    LogEntry,
    Payment,
    PaymentList,
    PaymentPlan,
    PaymentVerification,
    PaymentVerificationPlan,
    User,
)

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from hope.apps.core.exchange_rates.api import ExchangeRateClient
    from hope.models.currency import Currency

logger = logging.getLogger(__name__)


def _log_update(
    instance: Any,
    changes: dict,
    *,
    business_area: Any,
    program_pk: Any,
    user_id: str | None,
) -> None:
    """Write an UPDATE LogEntry for a change applied outside a logging view.

    Callers diff their own model against its ``ACTIVITY_LOG_MAPPING`` and pass the result in. Does
    by hand what log_entry.log_create() does - build the LogEntry, attach the program M2M - so the
    diff runs once instead of twice and an unchanged object writes no row at all, the same guard
    the admin save_model uses. Keep in step with log_create if it changes how it detects actions or
    resolves programs.

    The mappings include FK fields, which the diff dereferences to get a readable label, so each
    call costs a few extra SELECTs - fine for writes that happen once per payment list or payment plan, never per
    payment. ``user_id`` is None when a system task made the change.
    """
    if not changes:
        return
    log = LogEntry.objects.create(
        action=LogEntry.UPDATE,
        content_object=instance,
        user=User.objects.filter(pk=user_id).first() if user_id else None,
        business_area=business_area,
        object_repr=str(instance),
        changes=changes,
    )
    log.programs.add(program_pk)


def log_payment_list_change(
    payment_list: PaymentList,
    old_payment_list: PaymentList,
    user_id: str | None,
) -> None:
    """Log a PaymentList change made outside a logging view.

    Async tasks and the gateway/file sync flows touch the plan after the dispatching view took its
    ``log_create()`` snapshot, or without any view at all, so the status, steficon rule and totals
    they change would otherwise go unlogged.
    """
    _log_update(
        payment_list,
        create_diff(old_payment_list, payment_list, PaymentList.ACTIVITY_LOG_MAPPING),
        business_area=payment_list.business_area,
        program_pk=payment_list.program.pk,
        user_id=user_id,
    )


def log_payment_plan_change(
    payment_plan: PaymentPlan,
    old_payment_plan: PaymentPlan,
    user_id: str | None,
) -> None:
    """Log a PaymentPlan change made outside a logging view.

    The export and import tasks flip ``background_action_status`` after the dispatching view took
    its ``log_create()`` snapshot, so how the run ended - finished or error - would otherwise go
    unlogged.
    """
    program = payment_plan.cycle.program
    _log_update(
        payment_plan,
        create_diff(old_payment_plan, payment_plan, PaymentPlan.ACTIVITY_LOG_MAPPING),
        business_area=program.business_area,
        program_pk=program.pk,
        user_id=user_id,
    )


def log_follow_up_instruction_change(
    instruction: FollowUpInstruction,
    old_instruction: FollowUpInstruction,
    user_id: str | None,
) -> None:
    _log_update(
        instruction,
        create_diff(old_instruction, instruction, FollowUpInstruction.ACTIVITY_LOG_MAPPING),
        business_area=instruction.business_area,
        program_pk=instruction.program_id,
        user_id=user_id,
    )


def log_payment_list_event(
    payment_list: PaymentList | PaymentPlan | FollowUpInstruction,
    user: "AbstractBaseUser | AnonymousUser | None",
    changes: dict[str, Any],
) -> None:
    """Log a free-form entry on a payment list, payment plan or instruction (events the field diff cannot express)."""
    log = LogEntry.objects.create(
        action=LogEntry.UPDATE,
        content_object=payment_list,
        user=user,
        business_area=payment_list.business_area,
        object_repr=str(payment_list),
        changes=changes,
    )
    # program_cycle is a non-null FK and ProgramCycle.program is non-null, so program is always set.
    log.programs.add(payment_list.program.pk)


def log_payment_list_approval(
    payment_list: PaymentList | PaymentPlan | FollowUpInstruction,
    user: "AbstractBaseUser | AnonymousUser | None",
    approval_type: str,
    comment: str | None,
) -> None:
    """Record an approval-workflow event (approve/authorize/release/reject) on the PaymentList.

    The PaymentList status transition is logged separately; this adds a readable entry capturing
    WHO acted at which stage and any comment, which the field-diff log cannot express.
    """
    changes: dict[str, Any] = {"acceptance_process": {"from": None, "to": approval_type}}
    if comment:
        changes["comment"] = {"from": None, "to": comment}
    log_payment_list_event(payment_list, user, changes)


def log_payment_plan_supporting_document(
    payment_list: PaymentList | PaymentPlan | FollowUpInstruction,
    user: "AbstractBaseUser | AnonymousUser | None",
    title: str,
    *,
    created: bool,
) -> None:
    """Record upload/removal of a supporting (compliance) document on a plan, payment plan or instruction."""
    changes = {"supporting_document": {"from": None, "to": title} if created else {"from": title, "to": None}}
    log_payment_list_event(payment_list, user, changes)


def _value_repr(value: Any) -> str | None:
    """Stringify a value the same way create_diff() does (Decimals normalized)."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value.normalize())
    return str(value)


def _persist_payment_logs(logs: list[LogEntry], program_ids: list[Any]) -> None:
    """Insert N payment LogEntry rows and their program M2M links in a constant number of queries."""
    if not logs:
        return
    LogEntry.objects.bulk_create(logs, batch_size=1000)
    through = LogEntry.programs.through
    links = [
        through(logentry_id=log.pk, program_id=program_id)
        for log, program_id in zip(logs, program_ids, strict=True)
        if program_id
    ]
    if links:
        through.objects.bulk_create(links, batch_size=1000)


def bulk_log_payment_changes(
    old_new_pairs: "list[tuple[Payment | None, Payment]]",
    user: "User | None" = None,
) -> None:
    """Activity-log per-payment changes from in-memory old/new objects in one bulk insert.

    Use for bulk paths that already hold the mutated Payment objects (entitlement/delivery/status
    updates). Snapshot the old object with copy_model_object() BEFORE mutating, then pass the pairs.
    No-op diffs are skipped so unchanged rows do not create noise.

    ``user`` is the resolved acting user (None for system-initiated runs). Callers that only hold a
    user_id resolve it once before calling -- loop callers (gateway/steficon) resolve once and reuse,
    so the same user is not fetched on every flush.
    """
    content_type = ContentType.objects.get_for_model(Payment)
    logs: list[LogEntry] = []
    program_ids: list[Any] = []
    for old, new in old_new_pairs:
        changes = create_diff(old, new, Payment.ACTIVITY_LOG_MAPPING)
        if old is not None and not changes:
            continue
        logs.append(
            LogEntry(
                content_type=content_type,
                object_id=new.pk,
                action=LogEntry.UPDATE if old is not None else LogEntry.CREATE,
                user=user,
                business_area_id=new.business_area_id,
                object_repr=str(new),
                changes=changes,
            )
        )
        program_ids.append(new.program_id)
    _persist_payment_logs(logs, program_ids)


def log_payment_change(old: "Payment | None", new: Payment, user_id: str | None) -> None:
    """Activity-log a single payment change (manual edits: mark-as-failed, revert, ...)."""
    user = User.objects.filter(pk=user_id).first() if user_id else None
    bulk_log_payment_changes([(old, new)], user)


def get_number_of_samples(
    payment_records_sample_count: int,
    confidence_interval: int,
    margin_of_error: int | float,
) -> int:
    from statistics import NormalDist

    variable = 0.5
    # fix float division by zero
    margin_of_error = margin_of_error if margin_of_error > 0 else 0.01
    z_score = NormalDist().inv_cdf(confidence_interval + (1 - confidence_interval) / 2)
    theoretical_sample = (z_score**2) * variable * (1 - variable) / margin_of_error**2
    actual_sample = ceil(
        (payment_records_sample_count * theoretical_sample / (theoretical_sample + payment_records_sample_count)) * 1.5
    )
    return min(actual_sample, payment_records_sample_count)


def from_received_to_status(received: bool, received_amount: Decimal | float, delivered_amount: Decimal | float) -> str:
    received_amount_dec = to_decimal(received_amount)
    if received is None:
        return PaymentVerification.STATUS_PENDING
    if received:
        if received_amount_dec is None:
            return PaymentVerification.STATUS_RECEIVED
        if received_amount_dec == delivered_amount:
            return PaymentVerification.STATUS_RECEIVED
        return PaymentVerification.STATUS_RECEIVED_WITH_ISSUES
    return PaymentVerification.STATUS_NOT_RECEIVED


def to_decimal(received_amount: Decimal | float | int | str | None) -> Decimal | None:
    if received_amount is None or str(received_amount).strip() == "":
        return None

    try:
        if isinstance(received_amount, str):
            received_amount = float(received_amount.strip())
        return Decimal(f"{round(received_amount, 2):.2f}")
    except ValueError:
        return None


@no_type_check
def from_received_yes_no_to_status(received: bool, received_amount: float, delivered_amount: float) -> str:
    received_bool = None
    if received == "YES":
        received_bool = True
    elif received == "NO":
        received_bool = False
    return from_received_to_status(received_bool, received_amount, delivered_amount)


def calculate_counts(payment_verification_plan: PaymentVerificationPlan) -> None:
    payment_verification_plan.responded_count = payment_verification_plan.payment_record_verifications.filter(
        ~Q(status=PaymentVerification.STATUS_PENDING)
    ).count()
    payment_verification_plan.received_count = payment_verification_plan.payment_record_verifications.filter(
        Q(status=PaymentVerification.STATUS_RECEIVED)
    ).count()
    payment_verification_plan.not_received_count = payment_verification_plan.payment_record_verifications.filter(
        Q(status=PaymentVerification.STATUS_NOT_RECEIVED)
    ).count()
    payment_verification_plan.received_with_problems_count = (
        payment_verification_plan.payment_record_verifications.filter(
            Q(status=PaymentVerification.STATUS_RECEIVED_WITH_ISSUES)
        ).count()
    )


def get_quantity_in_usd(
    amount: Decimal | None,
    currency: "Currency | None",
    exchange_rate: None | Decimal | float,
    currency_exchange_date: dt.date,
    exchange_rates_client: "ExchangeRates | ExchangeRateClient | None" = None,
) -> Decimal | None:
    if amount is None:
        return None

    if amount == 0:
        return Decimal(0)

    currency_code = currency.vision_code if currency else None

    if not exchange_rate:
        if not exchange_rates_client:
            exchange_rates_client = ExchangeRates()
        exchange_rate = exchange_rates_client.get_exchange_rate_for_currency_code(currency_code, currency_exchange_date)

    if exchange_rate is None:
        return None

    return Decimal(amount / Decimal(exchange_rate)).quantize(Decimal(".01"))


def get_owner_unore_exchange_rate(
    owner: PaymentPlan | FollowUpInstruction, exchange_date: dt.date | None = None
) -> float | None:
    if owner.currency is None:
        return None
    if owner.currency.code == "USDC":
        return 1.0
    date = exchange_date or owner.currency_exchange_date
    return ExchangeRates().get_exchange_rate_for_currency_code(owner.currency.vision_code, date)


def apply_new_owner_un_rate(owner: PaymentPlan | FollowUpInstruction, applied_on: dt.date) -> None:
    try:
        unore_rate = get_owner_unore_exchange_rate(owner, applied_on)
    except RequestException as error:
        raise ValidationError("The UN exchange rate is unavailable. Please try again later.") from error
    if unore_rate is None:
        raise ValidationError("The UN exchange rate is unavailable. Please try again later.")
    try:
        owner.apply_exchange_rate(unore_rate, applied_on)
    except ValueError as error:
        raise ValidationError(
            "A positive UN exchange rate is required before child payments can be created."
        ) from error
    owner.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "updated_at", "version"])


def get_or_set_entitlement_exchange_rate(payment_list: PaymentList, applied_on: dt.date) -> Decimal:
    payment_plan = PaymentPlan.objects.select_related("currency").get(pk=payment_list.payment_plan_id)
    if payment_plan.background_action_status in (
        PaymentPlan.BackgroundActionStatus.RECALCULATING,
        PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR,
    ):
        raise ValidationError("Wait for the Payment Plan exchange rate recalculation before applying entitlement.")
    if payment_plan.exchange_rate is not None:
        return payment_plan.exchange_rate

    unore_rate = get_owner_unore_exchange_rate(payment_plan, applied_on)
    if unore_rate is None:
        raise ValidationError("A positive UN exchange rate is required before entitlement can be applied.")

    with transaction.atomic():
        payment_plan = PaymentPlan.objects.select_for_update(of=("self",)).get(pk=payment_plan.pk)
        if payment_plan.background_action_status in (
            PaymentPlan.BackgroundActionStatus.RECALCULATING,
            PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR,
        ):
            raise ValidationError("Wait for the Payment Plan exchange rate recalculation before applying entitlement.")
        if payment_plan.exchange_rate is not None:
            return payment_plan.exchange_rate
        try:
            rate = payment_plan.apply_exchange_rate(unore_rate, applied_on)
        except ValueError as error:
            raise ValidationError(
                "A positive UN exchange rate is required before entitlement can be applied."
            ) from error
        payment_plan.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "updated_at", "version"])
        return rate


def recalculate_owner_eligible_payment_usd_amounts(
    owner: PaymentPlan | FollowUpInstruction,
    payment_lists: list[PaymentList],
    rate: Decimal,
    exchange_date: dt.date,
) -> None:
    cycles = {}
    usd_fields = ["entitlement_quantity_usd", "delivered_quantity_usd"]
    for payment_list in payment_lists:
        updates = []
        for payment in payment_list.eligible_payments.select_related(
            "household_snapshot", "delivery_type", "currency"
        ).iterator(chunk_size=1000):
            payment.entitlement_quantity_usd = get_quantity_in_usd(
                payment.entitlement_quantity, owner.currency, rate, exchange_date
            )
            payment.delivered_quantity_usd = get_quantity_in_usd(
                payment.delivered_quantity, owner.currency, rate, exchange_date
            )
            updates.append(payment)
            if len(updates) == 1000:
                Payment.signature_manager.bulk_update_with_signature(updates, usd_fields, batch_size=1000)
                updates.clear()
        if updates:
            Payment.signature_manager.bulk_update_with_signature(updates, usd_fields, batch_size=1000)
        payment_list.update_money_fields()
        cycles[payment_list.program_cycle_id] = payment_list.program_cycle
    for cycle in cycles.values():
        cycle.save()


def update_owner_rate_for_authorization(
    owner: PaymentPlan | FollowUpInstruction, payment_lists: list[PaymentList], user: User
) -> tuple[dict[str, str | None] | None, bool]:
    if owner.background_action_status is not None:
        raise ValidationError(
            f"Cannot authorize while the background status is {owner.get_background_action_status_display()}."
        )
    original_rate = owner.exchange_rate
    checked_on = timezone.now().date()
    try:
        unore_rate = get_owner_unore_exchange_rate(owner, checked_on)
    except Exception:  # noqa: BLE001
        logger.exception(
            "UN exchange rate comparison failed for %s %s, authorizer %s, date %s",
            type(owner).__name__,
            owner.pk,
            user.pk,
            checked_on,
        )
        return None, True
    if unore_rate is None:
        logger.warning(
            "UN exchange rate comparison returned no rate for %s %s, authorizer %s, date %s",
            type(owner).__name__,
            owner.pk,
            user.pk,
            checked_on,
        )
        return None, True
    last_changed_on = owner.exchange_rate_last_changed_on
    old_owner = copy_model_object(owner)
    try:
        latest_rate = owner.apply_exchange_rate(unore_rate, checked_on)
    except ValueError:
        logger.warning(
            "UN exchange rate comparison returned an invalid rate for %s %s, authorizer %s, date %s",
            type(owner).__name__,
            owner.pk,
            user.pk,
            checked_on,
        )
        return None, True
    if latest_rate == original_rate:
        return None, False

    original_total = owner.total_entitled_quantity_usd
    owner.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "updated_at", "version"])
    user_id = str(user.pk)
    if isinstance(owner, PaymentPlan):
        log_payment_plan_change(owner, old_owner, user_id)
    else:
        log_follow_up_instruction_change(owner, old_owner, user_id)
    recalculate_owner_eligible_payment_usd_amounts(owner, payment_lists, latest_rate, checked_on)
    latest_total = owner.total_entitled_quantity_usd
    return {
        "original_rate": str(original_rate) if original_rate is not None else None,
        "latest_rate": str(latest_rate),
        "last_changed_on": last_changed_on.isoformat() if last_changed_on else None,
        "original_total_usd": str(original_total),
        "latest_total_usd": str(latest_total),
        "difference_usd": str(latest_total - original_total),
    }, False


def inactive_currency_reason(payment_list: PaymentList) -> str | None:
    """Why the plan's amounts must not be sent to a Financial Service Provider, or None when they may.

    FSPs receive only the ISO code, which after a redenomination names the active variant, so amounts
    in an inactive variant would be paid out in the wrong denomination.
    """
    currency = payment_list.currency
    if currency is None or currency.active:
        return None
    return (
        f"Payment List {payment_list.unicef_id}: currency {currency} is inactive; "
        f"its amounts cannot be sent to the Financial Service Provider."
    )


def normalize_score(value: float | str | Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(value).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def get_payment_delivered_quantity_status_and_value(
    delivered_quantity: int | float | str | None, entitlement_quantity: Decimal
) -> tuple[str, Decimal | None]:
    """Return status and delivered quantity.

    * Fully Delivered (entitled quantity = delivered quantity) [int, float, str]
    * Partially Delivered (entitled quantity > delivered quantity > 0) [int, float, str]
    * Not Delivered (0 = delivered quantity) [int, float, str]
    * Unsuccessful (failed at the delivery processing level) [-1.0]
    """
    delivered_quantity_decimal: Decimal = to_decimal(delivered_quantity)  # type: ignore

    if delivered_quantity_decimal is None:
        raise ValueError(f"Invalid delivered quantity {delivered_quantity}")

    if delivered_quantity_decimal < 0:
        return Payment.STATUS_ERROR, None

    if delivered_quantity_decimal == 0:
        return Payment.STATUS_NOT_DISTRIBUTED, delivered_quantity_decimal

    if delivered_quantity_decimal < entitlement_quantity:
        return Payment.STATUS_DISTRIBUTION_PARTIAL, delivered_quantity_decimal

    if delivered_quantity_decimal == entitlement_quantity:
        return Payment.STATUS_DISTRIBUTION_SUCCESS, delivered_quantity_decimal

    raise ValueError(f"Invalid delivered quantity {delivered_quantity}")


PREPARE_PAYMENT_LIST_LOCK_PREFIX = "prepare_payment_list_async_task_"


def generate_cache_key(data: dict[str, Any]) -> str:
    task_params_str = json.dumps(data)
    return PREPARE_PAYMENT_LIST_LOCK_PREFIX + hashlib.sha256(task_params_str.encode()).hexdigest()


def get_link(api_url: str) -> str:
    return frontend_url(api_url)
