"""Read-only report of what the Payment Plan Groups release does to the payment plans of every group.

Run on production before deploying the release that makes the group the Payment Plan. It changes nothing.

Blocking: do not deploy while anything is listed here. Payment migration 0089 refuses to run, or, for plans in the
middle of the Vision flow, it runs and leaves them stuck.
Review: the migration runs and changes data in these groups.

The migration splits groups whose plans differ, moves follow-up / top-up plans into linked groups and takes Follow-Up
Instruction plans out of their groups. This command repeats those steps in memory and checks the plans as they end up.

Usage:
    ./manage.py check_payment_plan_groups_before_release
    ./manage.py check_payment_plan_groups_before_release --business-area <slug>
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Count

from hope.contrib.vision.choices import VisionStatus
from hope.models import ApprovalProcess, PaymentPlan, PaymentPlanGroup

# These plans have no exchange rate yet: it is fetched when a plan is opened.
PLAN_STATUSES_WITHOUT_RATE = frozenset(PaymentPlan.PRE_PAYMENT_PLAN_STATUSES)
# A plan before the FSP lock belongs to an OPEN group; the FSP lock is the group lock.
PRE_LOCK_PLAN_STATUSES = PLAN_STATUSES_WITHOUT_RATE | {PaymentPlan.Status.OPEN, PaymentPlan.Status.LOCKED}
MID_APPROVAL_STATUSES = frozenset(
    {PaymentPlan.Status.IN_APPROVAL, PaymentPlan.Status.IN_AUTHORIZATION, PaymentPlan.Status.IN_REVIEW}
)
VISION_SETTLED_STATUSES = frozenset({VisionStatus.NOT_SENT.value, VisionStatus.RELEASED.value})
# When a group is split, the part whose plans are furthest along stays in the group.
STAGE_ORDER = (
    "ABORTED",
    "OPEN",
    "LOCKED",
    "IN_APPROVAL",
    "IN_AUTHORIZATION",
    "IN_REVIEW",
    "ACCEPTED",
    "FINISHED",
    "READY_FOR_CLOSURE",
    "CLOSED",
)
SPLIT_KEY_LABELS = ("status", "use_payment_gateway", "FSP", "currency", "exchange rate")


def group_status_for_plan_status(plan_status: str) -> str:
    if plan_status in PRE_LOCK_PLAN_STATUSES:
        return "OPEN"
    if plan_status == PaymentPlan.Status.LOCKED_FSP:
        return "LOCKED"
    return plan_status


@dataclass
class Plan:
    id: Any
    unicef_id: str | None
    group_id: Any
    status: str
    plan_type: str
    source_payment_plan_id: Any
    follow_up_instruction_id: Any
    follow_up_instruction_unicef_id: str | None
    fsp_id: Any
    fsp_name: str | None
    currency_id: Any
    currency_code: str | None
    use_payment_gateway: bool
    exchange_rate: Decimal | None
    dispersion_dates: tuple[Any, Any]
    vision_status: str

    @property
    def is_regular(self) -> bool:
        return self.plan_type == PaymentPlan.PlanType.REGULAR and self.follow_up_instruction_id is None

    @property
    def opened_rate(self) -> Decimal | None:
        return None if self.status in PLAN_STATUSES_WITHOUT_RATE else self.exchange_rate

    @property
    def split_key(self) -> tuple:
        return (
            group_status_for_plan_status(self.status),
            self.use_payment_gateway,
            self.fsp_id,
            self.currency_id,
            self.opened_rate,
        )

    @property
    def split_values(self) -> tuple:
        """Same as split_key, with the FSP name and currency code instead of ids, for the report."""
        return (
            group_status_for_plan_status(self.status),
            self.use_payment_gateway,
            self.fsp_name,
            self.currency_code,
            self.opened_rate,
        )


def bucket_plans(plans: Iterable[Plan]) -> list[list[Plan]]:
    """Put plans that can share a group together; a missing FSP, currency or rate is not a difference."""
    buckets: list[tuple[tuple, list[Plan]]] = []
    # Plans that have every value go first and decide the buckets; a plan missing a value then joins one.
    for plan in sorted(plans, key=lambda plan: plan.split_key.count(None)):
        key = plan.split_key
        for index, (bucket_key, bucket) in enumerate(buckets):
            if all(a is None or b is None or a == b for a, b in zip(bucket_key, key, strict=True)):
                bucket.append(plan)
                # The plan may bring a value the bucket was missing; later plans must agree with it too.
                buckets[index] = (first_present_values([bucket_key, key]), bucket)
                break
        else:
            buckets.append((key, [plan]))
    return [bucket for _, bucket in buckets]


def first_present_values(rows: Iterable[tuple]) -> tuple:
    """Return the first value that is not missing in every column."""
    return tuple(next((value for value in column if value is not None), None) for column in zip(*rows, strict=True))


def split_into_parts(plans: list[Plan]) -> list[list[Plan]]:
    """Return the plans of one group in the parts the migration splits it into, the part that stays first."""
    regular = [plan for plan in plans if plan.is_regular]
    if not regular:
        return [plans]
    parts = sorted(
        bucket_plans(regular),
        key=lambda part: STAGE_ORDER.index(group_status_for_plan_status(part[0].status)),
        reverse=True,
    )
    part_by_plan_id = {plan.id: part for part in parts for plan in part}
    for plan in plans:
        if not plan.is_regular:
            part_by_plan_id.get(plan.source_payment_plan_id, parts[0]).append(plan)
    return parts


@dataclass
class Owner:
    """A group or Follow-Up Instruction as it is after the release, with the plans it ends up with."""

    label: str
    plans: list[Plan]
    kind: str


@dataclass
class Section:
    title: str
    explanation: str
    lines: list[str] = field(default_factory=list)


class Command(BaseCommand):
    help = "Report Payment Plan Groups that need fixing before the Payment Plan Groups release (read-only)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--business-area", help="Only check this business area (slug).")

    def handle(self, *args: Any, **options: Any) -> None:
        groups = PaymentPlanGroup.objects.select_related("cycle__program__business_area")
        if business_area := options.get("business_area"):
            groups = groups.filter(cycle__program__business_area__slug=business_area)
        self.groups = {group.id: group for group in groups}
        self.plans_by_group = self._plans_by_group(self.groups.keys())
        self.parts_by_group = {group_id: split_into_parts(plans) for group_id, plans in self.plans_by_group.items()}
        self.owners = self._owners()

        blocking = [
            self._mixed_exchange_rates(),
            self._mixed_payment_gateway_flag(),
            self._vision_in_progress(),
        ]
        review = [
            self._split_groups(),
            self._several_plans_mid_approval(),
            self._instructions_with_different_fsp_or_currency(),
            self._mixed_dispersion_dates(),
        ]

        self.stdout.write(f"Checked {len(self.groups)} groups, {sum(map(len, self.plans_by_group.values()))} plans.\n")
        for heading, sections in (("BLOCKING", blocking), ("REVIEW", review)):
            self._write(heading, sections)
        blocking_count = sum(len(section.lines) for section in blocking)
        self.stdout.write(f"\nBlocking findings: {blocking_count}")

    @staticmethod
    def _plans_by_group(group_ids: Iterable) -> dict[Any, list[Plan]]:
        rows = PaymentPlan.all_objects.filter(is_removed=False, payment_plan_group_id__in=list(group_ids)).values_list(
            "id",
            "unicef_id",
            "payment_plan_group_id",
            "status",
            "plan_type",
            "source_payment_plan_id",
            "follow_up_instruction_id",
            "follow_up_instruction__unicef_id",
            "financial_service_provider_id",
            "financial_service_provider__name",
            "currency_id",
            "currency__code",
            "use_payment_gateway",
            "exchange_rate",
            "dispersion_start_date",
            "dispersion_end_date",
            "internal_data__vision__status",
        )
        plans_by_group: dict[Any, list[Plan]] = defaultdict(list)
        for row in rows.order_by("created_at"):
            plans_by_group[row[2]].append(
                Plan(
                    id=row[0],
                    unicef_id=row[1],
                    group_id=row[2],
                    status=row[3],
                    plan_type=row[4],
                    source_payment_plan_id=row[5],
                    follow_up_instruction_id=row[6],
                    follow_up_instruction_unicef_id=row[7],
                    fsp_id=row[8],
                    fsp_name=row[9],
                    currency_id=row[10],
                    currency_code=row[11],
                    use_payment_gateway=row[12],
                    exchange_rate=row[13],
                    dispersion_dates=(row[14], row[15]),
                    vision_status=row[16] or VisionStatus.NOT_SENT.value,
                )
            )
        return plans_by_group

    def _label(self, group_id: Any) -> str:
        group = self.groups[group_id]
        program = group.cycle.program
        return f"{program.business_area.slug} | {program.name} | {group.cycle.title} | {group.unicef_id} '{group.name}'"

    def _owners(self) -> list[Owner]:
        owners: list[Owner] = []
        plans_by_instruction: dict[Any, list[Plan]] = defaultdict(list)
        for group_id, parts in self.parts_by_group.items():
            for part in parts:
                owners.append(Owner(self._label(group_id), [plan for plan in part if plan.is_regular], "group"))
                children_by_type: dict[str, list[Plan]] = defaultdict(list)
                for plan in part:
                    if plan.follow_up_instruction_id is not None:
                        plans_by_instruction[plan.follow_up_instruction_id].append(plan)
                    elif not plan.is_regular:
                        children_by_type[plan.plan_type].append(plan)
                for plan_type, children in children_by_type.items():
                    owners.extend(
                        Owner(f"{self._label(group_id)} | new linked {plan_type} group", bucket, "linked")
                        for bucket in bucket_plans(children)
                    )
        owners.extend(
            Owner(
                f"{self._label(plans[0].group_id)} | instruction {plans[0].follow_up_instruction_unicef_id}",
                plans,
                "instruction",
            )
            for plans in plans_by_instruction.values()
        )
        return owners

    @staticmethod
    def _plan_list(plans: Iterable[Plan], value: Any) -> str:
        return ", ".join(f"{plan.unicef_id}={value(plan)}" for plan in plans)

    def _split_groups(self) -> Section:
        section = Section(
            "Groups the migration splits",
            "The first part stays in the group, every other part moves to a new group.",
        )
        for group_id, parts in self.parts_by_group.items():
            if len(parts) == 1:
                continue
            values = [first_present_values(plan.split_values for plan in part if plan.is_regular) for part in parts]
            differing = [index for index in range(len(SPLIT_KEY_LABELS)) if len({value[index] for value in values}) > 1]
            section.lines.append(
                f"{self._label(group_id)}: "
                + " / ".join(
                    f"{', '.join(str(plan.unicef_id) for plan in part)} "
                    f"({', '.join(f'{SPLIT_KEY_LABELS[index]}={value[index]}' for index in differing)})"
                    for part, value in zip(parts, values, strict=True)
                )
            )
        return section

    def _several_plans_mid_approval(self) -> Section:
        section = Section(
            "Several plans mid-approval in one group",
            "Only the newest approval process stays active. Approvals on the other plans no longer count.",
        )
        mid_approval = [
            owner
            for owner in self.owners
            if owner.kind != "instruction" and sum(plan.status in MID_APPROVAL_STATUSES for plan in owner.plans) > 1
        ]
        approvals_by_plan = self._approvals_on_latest_process(plan.id for owner in mid_approval for plan in owner.plans)
        for owner in mid_approval:
            section.lines.append(
                f"{owner.label}: "
                + self._plan_list(owner.plans, lambda p: f"{p.status} ({approvals_by_plan.get(p.id, 0)} approvals)")
            )
        return section

    @staticmethod
    def _approvals_on_latest_process(plan_ids: Iterable) -> dict[Any, int]:
        processes = (
            ApprovalProcess.objects.filter(payment_plan_id__in=list(plan_ids))
            .annotate(approvals_count=Count("approvals"))
            .order_by("payment_plan_id", "-created_at")
            .values_list("payment_plan_id", "approvals_count")
        )
        approvals: dict[Any, int] = {}
        for plan_id, approvals_count in processes:
            approvals.setdefault(plan_id, approvals_count)
        return approvals

    def _instructions_with_different_fsp_or_currency(self) -> Section:
        section = Section(
            "Follow-Up Instructions whose plans have different FSP or currency",
            "The instruction takes the FSP and currency of its oldest plan that has them.",
        )
        for owner in self.owners:
            if owner.kind == "instruction" and self._differ_in_fsp_or_currency(owner.plans):
                section.lines.append(
                    f"{owner.label}: {self._plan_list(owner.plans, lambda p: f'{p.fsp_name} {p.currency_code}')}"
                )
        return section

    @staticmethod
    def _differ_in_fsp_or_currency(plans: list[Plan]) -> bool:
        return (
            len({plan.fsp_id for plan in plans} - {None}) > 1 or len({plan.currency_id for plan in plans} - {None}) > 1
        )

    def _mixed_payment_gateway_flag(self) -> Section:
        section = Section(
            "Plans with different use_payment_gateway flag",
            "Every Follow-Up Instruction gets one flag. Groups are split by it, instructions are not.",
        )
        for owner in self.owners:
            if len({plan.use_payment_gateway for plan in owner.plans}) > 1:
                section.lines.append(f"{owner.label}: {self._plan_list(owner.plans, lambda p: p.use_payment_gateway)}")
        return section

    def _mixed_exchange_rates(self) -> Section:
        section = Section(
            "Plans with different exchange rates",
            "Every Follow-Up Instruction gets one exchange rate. Groups are split by it, instructions are not.",
        )
        for owner in self.owners:
            rated = [plan for plan in owner.plans if plan.opened_rate is not None]
            if len({plan.opened_rate for plan in rated}) > 1:
                section.lines.append(
                    f"{owner.label}: {self._plan_list(rated, lambda p: f'{p.opened_rate} ({p.status})')}"
                )
        return section

    def _mixed_dispersion_dates(self) -> Section:
        section = Section(
            "Plans with different dispersion dates",
            "Every group and Follow-Up Instruction gets the earliest start and the latest end of its plans.",
        )
        for owner in self.owners:
            dated = [plan for plan in owner.plans if any(plan.dispersion_dates)]
            if len({plan.dispersion_dates for plan in dated}) > 1:
                section.lines.append(
                    f"{owner.label}: "
                    + self._plan_list(dated, lambda p: f"{p.dispersion_dates[0]}..{p.dispersion_dates[1]}")
                )
        return section

    def _vision_in_progress(self) -> Section:
        section = Section(
            "Plans in the middle of the Vision flow",
            "Vision answers with the plan's number, which HOPE no longer finds after the release, so the plan is never "
            "released. Finish these plans, or reject them, before the deploy.",
        )
        for owner in self.owners:
            in_progress = [plan for plan in owner.plans if plan.vision_status not in VISION_SETTLED_STATUSES]
            if in_progress:
                section.lines.append(f"{owner.label}: {self._plan_list(in_progress, lambda p: p.vision_status)}")
        return section

    def _write(self, heading: str, sections: list[Section]) -> None:
        self.stdout.write(f"\n===== {heading} =====")
        for section in sections:
            self.stdout.write(f"\n--- {section.title}: {len(section.lines)} ---")
            self.stdout.write(section.explanation)
            for line in section.lines:
                self.stdout.write(f"  {line}")
