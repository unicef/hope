from collections import defaultdict
import re

from django.db import migrations, transaction
from django.db.models import Exists, F, OuterRef, Subquery

from hope.api.caches import get_or_create_cache_key, increment_business_area_and_program_version, increment_cache_key

OLD_DEFAULT_NAME = "Default Group"
NEW_DEFAULT_NAME = "Default Payment Plan"
OLD_SUFFIX = " Group"
NEW_SUFFIX = " Payment Plan"
NAME_MAX_LENGTH = 255
BATCH_SIZE = 1000
# What a split part and a linked payment plan add to the name of the payment plan they come from.
DERIVED_SUFFIX = re.compile(r"( \(\d+\)| (Follow Up|Top Up|Top Up Amendment) \d+)+")
# The cached lists a renamed payment plan invalidates when it is saved in the application.
PROGRAM_LIST_CACHE_KEYS = (
    "payment_plans_list",
    "payment_lists_list",
    "target_populations_list",
    "payment_verifications_list",
)
MANAGERIAL_LIST_CACHE_KEY = "management_payment_plans_list"
CLOSED_BY_FIELDS = ("closed_by_id", "closed_by_name", "closed_by_job_title", "closed_by_job_title_source")


def invalidate_payment_plan_list_caches(apps, schema_editor):
    """Bump the cached list versions of every program with payment plans; migrations do not send the signals that do."""
    PaymentPlan = apps.get_model("payment", "PaymentPlan")
    scopes = list(
        PaymentPlan.objects.order_by()
        .values_list("cycle__program__business_area__slug", "cycle__program__code")
        .distinct()
    )
    transaction.on_commit(lambda: _bump_cache_versions(scopes), robust=True)


def _bump_cache_versions(scopes):
    for business_area_slug, program_code in scopes:
        for cache_key in PROGRAM_LIST_CACHE_KEYS:
            increment_business_area_and_program_version(business_area_slug, program_code, cache_key)
    for business_area_slug in {business_area_slug for business_area_slug, _ in scopes}:
        business_area_version = get_or_create_cache_key(f"{business_area_slug}:version", 1)
        increment_cache_key(f"{business_area_slug}:{business_area_version}:{MANAGERIAL_LIST_CACHE_KEY}")


def delete_unused_default_payment_plans(apps, schema_editor):
    """Delete the payment plan every new cycle was given, where nobody used it.

    Unused: still under its default name, with nothing set on it and nothing in it or linked to it.
    """
    PaymentPlan = apps.get_model("payment", "PaymentPlan")
    PaymentPlan.objects.filter(
        name__in=(OLD_DEFAULT_NAME, NEW_DEFAULT_NAME),
        status="OPEN",
        plan_type="REGULAR",
        financial_service_provider__isnull=True,
        currency__isnull=True,
        dispersion_start_date__isnull=True,
        dispersion_end_date__isnull=True,
        source_payment_plan__isnull=True,
        payment_lists__isnull=True,
        linked_payment_plans__isnull=True,
        documents__isnull=True,
        approval_process__isnull=True,
        funds_commitment_headers__isnull=True,
    ).delete()


def copy_closed_by_from_payment_lists(apps, schema_editor):
    """Give a closed payment plan the person who closed its payment lists, as stored on the list closed last.

    Payment lists were closed one by one before payment plans could be closed, so those plans have nobody recorded.
    """
    PaymentPlan = apps.get_model("payment", "PaymentPlan")
    PaymentList = apps.get_model("payment", "PaymentList")
    closed_list = PaymentList.objects.filter(
        payment_plan_id=OuterRef("pk"), is_removed=False, status="CLOSED", closed_by__isnull=False
    ).order_by(F("status_date").desc(), "-created_at")
    PaymentPlan.objects.filter(Exists(closed_list), status="CLOSED", closed_by__isnull=True).update(
        **{field: Subquery(closed_list.values(field)[:1]) for field in CLOSED_BY_FIELDS}
    )


def rename_payment_plans_named_as_groups(apps, schema_editor):
    """Replace "Group" in the names payment plans were given automatically when they were groups.

    payment/0069 put every payment list in a group named "<list name> Group" and every new cycle got a
    "Default Group"; split parts and linked payment plans added their own ending to those names. A name somebody
    chose stays, and so does a name whose replacement is already used in the cycle.
    """
    PaymentPlan = apps.get_model("payment", "PaymentPlan")
    PaymentList = apps.get_model("payment", "PaymentList")
    cycle_ids = PaymentPlan.objects.filter(name__contains=OLD_SUFFIX).values("cycle_id")

    plans_by_cycle = defaultdict(list)
    for cycle_id, plan_id, name in (
        PaymentPlan.objects.filter(cycle_id__in=cycle_ids).order_by("created_at").values_list("cycle_id", "id", "name")
    ):
        plans_by_cycle[cycle_id].append((plan_id, name))
    list_names_by_plan_id = defaultdict(set)
    for plan_id, name in PaymentList.objects.filter(payment_plan__cycle_id__in=cycle_ids).values_list(
        "payment_plan_id", "name"
    ):
        list_names_by_plan_id[plan_id].add(name)

    renamed = [
        PaymentPlan(id=plan_id, name=name)
        for plans in plans_by_cycle.values()
        for plan_id, name in new_names(plans, list_names_by_plan_id).items()
    ]
    PaymentPlan.objects.bulk_update(renamed, ["name"], batch_size=BATCH_SIZE)


def new_names(plans, list_names_by_plan_id):
    """Return the new name by plan id for the (id, name) payment plans of one cycle that get renamed."""
    # Never rename to a name in use, not even one that is itself renamed: names are unique within the cycle.
    taken = {name for _, name in plans}
    renamed_by_old_name = {}
    names = {}
    for plan_id, name in plans:
        new_name = _new_automatic_name(name, plans, list_names_by_plan_id)
        if new_name and new_name not in taken:
            taken.add(new_name)
            renamed_by_old_name[name] = new_name
            names[plan_id] = new_name
    for plan_id, name in plans:
        new_name = _new_derived_name(name, renamed_by_old_name)
        if new_name and new_name not in taken:
            taken.add(new_name)
            names[plan_id] = new_name
    return names


def _new_automatic_name(name, plans, list_names_by_plan_id):
    if name == OLD_DEFAULT_NAME:
        return NEW_DEFAULT_NAME
    if not name.endswith(OLD_SUFFIX):
        return None
    list_name = name.removesuffix(OLD_SUFFIX)
    # Only a name built from a payment list of the plan was given automatically. The split of 0089 may have moved
    # that list to a part of the plan, so the plans derived from this one count too.
    own_list_names = {
        own_list_name
        for plan_id, plan_name in plans
        if plan_name == name or _derived_ending(plan_name, name)
        for own_list_name in list_names_by_plan_id[plan_id]
    }
    if list_name not in own_list_names or list_name.lower().endswith(NEW_SUFFIX.strip().lower()):
        return None
    return f"{list_name[: NAME_MAX_LENGTH - len(NEW_SUFFIX)]}{NEW_SUFFIX}"


def _new_derived_name(name, renamed_by_old_name):
    for old_name, new_name in renamed_by_old_name.items():
        if ending := _derived_ending(name, old_name):
            return f"{new_name[: NAME_MAX_LENGTH - len(ending)]}{ending}"
    return None


def _derived_ending(name, source_name):
    ending = name[len(source_name) :]
    return ending if name.startswith(source_name) and DERIVED_SUFFIX.fullmatch(ending) else None


class Migration(migrations.Migration):
    dependencies = [
        ("payment", "0095_migration"),
        ("vision", "0008_migration"),
    ]

    operations = [
        migrations.RunPython(invalidate_payment_plan_list_caches, migrations.RunPython.noop),
        migrations.RunPython(delete_unused_default_payment_plans, migrations.RunPython.noop),
        migrations.RunPython(rename_payment_plans_named_as_groups, migrations.RunPython.noop),
        migrations.RunPython(copy_closed_by_from_payment_lists, migrations.RunPython.noop),
    ]
