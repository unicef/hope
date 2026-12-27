from datetime import datetime
import importlib

from django.apps import apps
from django.core.cache import cache
from django.utils import timezone
import pytest

from extras.test_utils.factories import PaymentListFactory, PaymentPlanFactory, ProgramCycleFactory, UserFactory
from extras.test_utils.factories.payment import FinancialServiceProviderFactory
from hope.api.caches import business_area_and_program_version_key, get_or_create_cache_key
from hope.models import PaymentList, PaymentPlan, ProgramCycle, User

pytestmark = pytest.mark.django_db

migration_module = importlib.import_module("hope.apps.payment.migrations.0096_migration")


@pytest.fixture
def cycle() -> ProgramCycle:
    return ProgramCycleFactory()


@pytest.fixture
def plan_named_after_its_list(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, name="Food March Group")
    PaymentListFactory(program_cycle=cycle, payment_plan=plan, name="Food March")
    return plan


@pytest.fixture
def split_part_of_plan_named_after_its_list(plan_named_after_its_list: PaymentPlan) -> PaymentPlan:
    return PaymentPlanFactory(cycle=plan_named_after_its_list.cycle, name="Food March Group (2)")


@pytest.fixture
def follow_up_of_split_part_of_plan_named_after_its_list(plan_named_after_its_list: PaymentPlan) -> PaymentPlan:
    return PaymentPlanFactory(cycle=plan_named_after_its_list.cycle, name="Food March Group (2) Follow Up 1")


@pytest.fixture
def plan_whose_list_moved_to_its_split_part(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, name="Food March Group")
    split_part = PaymentPlanFactory(cycle=cycle, name="Food March Group (2)")
    PaymentListFactory(program_cycle=cycle, payment_plan=split_part, name="Food March")
    return plan


@pytest.fixture
def plan_named_like_a_list_of_another_plan(cycle: ProgramCycle) -> PaymentPlan:
    other_plan = PaymentPlanFactory(cycle=cycle, name="Other")
    PaymentListFactory(program_cycle=cycle, payment_plan=other_plan, name="Women")
    return PaymentPlanFactory(cycle=cycle, name="Women Group")


@pytest.fixture
def plan_with_the_new_name_already(plan_named_after_its_list: PaymentPlan) -> PaymentPlan:
    return PaymentPlanFactory(cycle=plan_named_after_its_list.cycle, name="Food March Payment Plan")


@pytest.fixture
def plan_named_by_a_user(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, name="Women Group")
    PaymentListFactory(program_cycle=cycle, payment_plan=plan, name="Food March")
    return plan


@pytest.fixture
def split_part_of_plan_named_by_a_user(plan_named_by_a_user: PaymentPlan) -> PaymentPlan:
    return PaymentPlanFactory(cycle=plan_named_by_a_user.cycle, name="Women Group (2)")


@pytest.fixture
def plan_named_after_list_called_payment_plan(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, name="March Payment Plan Group")
    PaymentListFactory(program_cycle=cycle, payment_plan=plan, name="March Payment Plan")
    return plan


@pytest.fixture
def plan_named_after_its_list_with_long_name(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, name=f"{'a' * 249} Group")
    PaymentListFactory(program_cycle=cycle, payment_plan=plan, name="a" * 249)
    return plan


@pytest.fixture
def default_group(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=cycle, name="Default Group")


@pytest.fixture
def default_group_next_to_default_payment_plan(cycle: ProgramCycle) -> PaymentPlan:
    PaymentPlanFactory(cycle=cycle, name="Default Payment Plan")
    return PaymentPlanFactory(cycle=cycle, name="Default Group")


@pytest.fixture
def unused_default_payment_plan(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        cycle=cycle, name="Default Payment Plan", dispersion_start_date=None, dispersion_end_date=None
    )


@pytest.fixture
def unused_default_group(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=cycle, name="Default Group", dispersion_start_date=None, dispersion_end_date=None)


@pytest.fixture
def unused_payment_plan_named_by_a_user(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=cycle, name="March", dispersion_start_date=None, dispersion_end_date=None)


@pytest.fixture
def default_payment_plan_with_list(unused_default_payment_plan: PaymentPlan) -> PaymentPlan:
    PaymentListFactory(program_cycle=unused_default_payment_plan.cycle, payment_plan=unused_default_payment_plan)
    return unused_default_payment_plan


@pytest.fixture
def default_payment_plan_with_removed_list(unused_default_payment_plan: PaymentPlan) -> PaymentPlan:
    PaymentListFactory(
        program_cycle=unused_default_payment_plan.cycle, payment_plan=unused_default_payment_plan, is_removed=True
    )
    return unused_default_payment_plan


@pytest.fixture
def default_payment_plan_with_fsp(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        cycle=cycle,
        name="Default Payment Plan",
        financial_service_provider=FinancialServiceProviderFactory(),
        dispersion_start_date=None,
        dispersion_end_date=None,
    )


@pytest.fixture
def default_payment_plan_with_dispersion_dates(cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=cycle, name="Default Payment Plan")


@pytest.fixture
def default_payment_plan_with_linked_plan(unused_default_payment_plan: PaymentPlan) -> PaymentPlan:
    PaymentPlanFactory(
        cycle=unused_default_payment_plan.cycle,
        name="Default Payment Plan Follow Up 1",
        plan_type=PaymentList.PlanType.FOLLOW_UP,
        source_payment_plan=unused_default_payment_plan,
    )
    return unused_default_payment_plan


def test_delete_arrange_unused_default_payment_plan_act_migrate_assert_deleted(
    unused_default_payment_plan: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert not PaymentPlan.objects.filter(pk=unused_default_payment_plan.pk).exists()


def test_delete_arrange_unused_default_group_act_migrate_assert_deleted(unused_default_group: PaymentPlan) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert not PaymentPlan.objects.filter(pk=unused_default_group.pk).exists()


def test_delete_arrange_unused_plan_named_by_a_user_act_migrate_assert_kept(
    unused_payment_plan_named_by_a_user: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=unused_payment_plan_named_by_a_user.pk).exists()


def test_delete_arrange_default_payment_plan_with_list_act_migrate_assert_kept(
    default_payment_plan_with_list: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=default_payment_plan_with_list.pk).exists()


def test_delete_arrange_default_payment_plan_with_removed_list_act_migrate_assert_kept(
    default_payment_plan_with_removed_list: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=default_payment_plan_with_removed_list.pk).exists()


def test_delete_arrange_default_payment_plan_with_fsp_act_migrate_assert_kept(
    default_payment_plan_with_fsp: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=default_payment_plan_with_fsp.pk).exists()


def test_delete_arrange_default_payment_plan_with_dispersion_dates_act_migrate_assert_kept(
    default_payment_plan_with_dispersion_dates: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=default_payment_plan_with_dispersion_dates.pk).exists()


def test_delete_arrange_default_payment_plan_with_linked_plan_act_migrate_assert_kept(
    default_payment_plan_with_linked_plan: PaymentPlan,
) -> None:
    migration_module.delete_unused_default_payment_plans(apps, schema_editor=None)

    assert PaymentPlan.objects.filter(pk=default_payment_plan_with_linked_plan.pk).exists()


def test_rename_arrange_plan_named_after_its_list_act_migrate_assert_group_replaced(
    plan_named_after_its_list: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_after_its_list.refresh_from_db()
    assert plan_named_after_its_list.name == "Food March Payment Plan"


def test_rename_arrange_default_group_act_migrate_assert_default_payment_plan(default_group: PaymentPlan) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    default_group.refresh_from_db()
    assert default_group.name == "Default Payment Plan"


def test_rename_arrange_split_part_act_migrate_assert_renamed_with_its_ending(
    split_part_of_plan_named_after_its_list: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    split_part_of_plan_named_after_its_list.refresh_from_db()
    assert split_part_of_plan_named_after_its_list.name == "Food March Payment Plan (2)"


def test_rename_arrange_follow_up_of_split_part_act_migrate_assert_renamed_with_its_ending(
    follow_up_of_split_part_of_plan_named_after_its_list: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    follow_up_of_split_part_of_plan_named_after_its_list.refresh_from_db()
    assert follow_up_of_split_part_of_plan_named_after_its_list.name == "Food March Payment Plan (2) Follow Up 1"


def test_rename_arrange_list_moved_to_split_part_act_migrate_assert_group_replaced(
    plan_whose_list_moved_to_its_split_part: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_whose_list_moved_to_its_split_part.refresh_from_db()
    assert plan_whose_list_moved_to_its_split_part.name == "Food March Payment Plan"


def test_rename_arrange_long_name_act_migrate_assert_new_name_fits_the_column(
    plan_named_after_its_list_with_long_name: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_after_its_list_with_long_name.refresh_from_db()
    assert plan_named_after_its_list_with_long_name.name == f"{'a' * 242} Payment Plan"


def test_rename_arrange_plan_named_by_a_user_act_migrate_assert_name_kept(plan_named_by_a_user: PaymentPlan) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_by_a_user.refresh_from_db()
    assert plan_named_by_a_user.name == "Women Group"


def test_rename_arrange_plan_named_like_a_list_of_another_plan_act_migrate_assert_name_kept(
    plan_named_like_a_list_of_another_plan: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_like_a_list_of_another_plan.refresh_from_db()
    assert plan_named_like_a_list_of_another_plan.name == "Women Group"


def test_rename_arrange_split_part_of_plan_named_by_a_user_act_migrate_assert_name_kept(
    split_part_of_plan_named_by_a_user: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    split_part_of_plan_named_by_a_user.refresh_from_db()
    assert split_part_of_plan_named_by_a_user.name == "Women Group (2)"


def test_rename_arrange_new_name_used_in_the_cycle_act_migrate_assert_name_kept(
    plan_named_after_its_list: PaymentPlan, plan_with_the_new_name_already: PaymentPlan
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_after_its_list.refresh_from_db()
    assert plan_named_after_its_list.name == "Food March Group"


def test_rename_arrange_list_called_payment_plan_act_migrate_assert_name_kept(
    plan_named_after_list_called_payment_plan: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    plan_named_after_list_called_payment_plan.refresh_from_db()
    assert plan_named_after_list_called_payment_plan.name == "March Payment Plan Group"


def test_rename_arrange_default_group_next_to_default_payment_plan_act_migrate_assert_name_kept(
    default_group_next_to_default_payment_plan: PaymentPlan,
) -> None:
    migration_module.rename_payment_plans_named_as_groups(apps, schema_editor=None)

    default_group_next_to_default_payment_plan.refresh_from_db()
    assert default_group_next_to_default_payment_plan.name == "Default Group"


@pytest.fixture
def user_who_closed_last() -> User:
    return UserFactory()


@pytest.fixture
def closed_plan_without_closed_by(cycle: ProgramCycle, user_who_closed_last: User) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.CLOSED)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=plan,
        status=PaymentList.Status.CLOSED,
        status_date=timezone.make_aware(datetime(2026, 3, 1)),
        closed_by=UserFactory(),
    )
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=plan,
        status=PaymentList.Status.CLOSED,
        status_date=timezone.make_aware(datetime(2026, 3, 5)),
        closed_by=user_who_closed_last,
        closed_by_name="Ana Closer",
        closed_by_job_title="Finance Officer",
        closed_by_job_title_source="AD",
    )
    return plan


@pytest.fixture
def closed_plan_with_closed_by(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.CLOSED, closed_by=UserFactory())
    PaymentListFactory(
        program_cycle=cycle, payment_plan=plan, status=PaymentList.Status.CLOSED, closed_by=UserFactory()
    )
    return plan


@pytest.fixture
def open_plan_with_closed_list(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.OPEN)
    PaymentListFactory(
        program_cycle=cycle, payment_plan=plan, status=PaymentList.Status.CLOSED, closed_by=UserFactory()
    )
    return plan


@pytest.fixture
def closed_plan_whose_closed_list_is_removed(cycle: ProgramCycle) -> PaymentPlan:
    plan = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.CLOSED)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=plan,
        status=PaymentList.Status.CLOSED,
        closed_by=UserFactory(),
        is_removed=True,
    )
    return plan


def test_copy_closed_by_arrange_closed_plan_without_closed_by_act_migrate_assert_copied_from_list_closed_last(
    closed_plan_without_closed_by: PaymentPlan, user_who_closed_last: User
) -> None:
    migration_module.copy_closed_by_from_payment_lists(apps, schema_editor=None)

    closed_plan_without_closed_by.refresh_from_db()
    assert closed_plan_without_closed_by.closed_by == user_who_closed_last
    assert closed_plan_without_closed_by.closed_by_name == "Ana Closer"
    assert closed_plan_without_closed_by.closed_by_job_title == "Finance Officer"
    assert closed_plan_without_closed_by.closed_by_job_title_source == "AD"


def test_copy_closed_by_arrange_closed_plan_with_closed_by_act_migrate_assert_kept(
    closed_plan_with_closed_by: PaymentPlan,
) -> None:
    closed_by = closed_plan_with_closed_by.closed_by

    migration_module.copy_closed_by_from_payment_lists(apps, schema_editor=None)

    closed_plan_with_closed_by.refresh_from_db()
    assert closed_plan_with_closed_by.closed_by == closed_by


def test_copy_closed_by_arrange_open_plan_with_closed_list_act_migrate_assert_not_set(
    open_plan_with_closed_list: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_payment_lists(apps, schema_editor=None)

    open_plan_with_closed_list.refresh_from_db()
    assert open_plan_with_closed_list.closed_by is None


def test_copy_closed_by_arrange_closed_list_is_removed_act_migrate_assert_not_set(
    closed_plan_whose_closed_list_is_removed: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_payment_lists(apps, schema_editor=None)

    closed_plan_whose_closed_list_is_removed.refresh_from_db()
    assert closed_plan_whose_closed_list_is_removed.closed_by is None


@pytest.fixture
def plan_list_version_key(plan_named_by_a_user: PaymentPlan) -> str:
    program = plan_named_by_a_user.cycle.program
    return business_area_and_program_version_key(program.business_area.slug, program.code, "payment_plans_list")


@pytest.fixture
def managerial_list_version_key(plan_named_by_a_user: PaymentPlan) -> str:
    business_area_slug = plan_named_by_a_user.cycle.program.business_area.slug
    business_area_version = get_or_create_cache_key(f"{business_area_slug}:version", 1)
    return f"{business_area_slug}:{business_area_version}:management_payment_plans_list"


def test_invalidate_caches_arrange_program_with_plan_act_migrate_assert_plan_list_version_bumped(
    plan_list_version_key: str, django_capture_on_commit_callbacks
) -> None:
    version_before = get_or_create_cache_key(plan_list_version_key, 1)

    with django_capture_on_commit_callbacks(execute=True):
        migration_module.invalidate_payment_plan_list_caches(apps, schema_editor=None)

    assert cache.get(plan_list_version_key) == version_before + 1


def test_invalidate_caches_arrange_program_with_plan_act_migrate_assert_managerial_list_version_bumped(
    managerial_list_version_key: str, django_capture_on_commit_callbacks
) -> None:
    version_before = get_or_create_cache_key(managerial_list_version_key, 1)

    with django_capture_on_commit_callbacks(execute=True):
        migration_module.invalidate_payment_plan_list_caches(apps, schema_editor=None)

    assert cache.get(managerial_list_version_key) == version_before + 1
