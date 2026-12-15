import importlib

from django.apps import apps
import pytest

from extras.test_utils.factories import FollowUpInstructionFactory, PaymentPlanFactory, UserFactory
from hope.models import FollowUpInstruction, PaymentPlan, User

pytestmark = pytest.mark.django_db

migration_module = importlib.import_module("hope.apps.payment.migrations.0094_migration")


@pytest.fixture
def user() -> User:
    return UserFactory(
        first_name="Jan", last_name="Kowalski", email="jan.kowalski@example.com", job_title="Programme Officer"
    )


@pytest.fixture
def nameless_user() -> User:
    return UserFactory(first_name="", last_name="", email="nameless@example.com", job_title="Finance Officer")


@pytest.fixture
def plan_closed_without_snapshot(user: User) -> PaymentPlan:
    return PaymentPlanFactory(status=PaymentPlan.Status.CLOSED, closed_by=user)


@pytest.fixture
def plan_closed_by_nameless_user(nameless_user: User) -> PaymentPlan:
    return PaymentPlanFactory(status=PaymentPlan.Status.CLOSED, closed_by=nameless_user)


@pytest.fixture
def plan_closed_with_ad_snapshot(user: User) -> PaymentPlan:
    return PaymentPlanFactory(
        status=PaymentPlan.Status.CLOSED,
        closed_by=user,
        closed_by_name="Old Name",
        closed_by_job_title="Old Title",
        closed_by_job_title_source="AD",
    )


@pytest.fixture
def plan_not_closed() -> PaymentPlan:
    return PaymentPlanFactory(status=PaymentPlan.Status.FINISHED, closed_by=None)


@pytest.fixture
def instruction_closed_without_snapshot(user: User) -> FollowUpInstruction:
    return FollowUpInstructionFactory(closed_by=user)


def test_copy_closed_by_arrange_plan_without_snapshot_act_migrate_assert_user_record_copied(
    plan_closed_without_snapshot: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps, schema_editor=None)

    plan_closed_without_snapshot.refresh_from_db()
    assert plan_closed_without_snapshot.closed_by_name == "Jan Kowalski"
    assert plan_closed_without_snapshot.closed_by_job_title == "Programme Officer"
    assert plan_closed_without_snapshot.closed_by_job_title_source == "USER_RECORD"


def test_copy_closed_by_arrange_user_without_names_act_migrate_assert_email_as_name(
    plan_closed_by_nameless_user: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps, schema_editor=None)

    plan_closed_by_nameless_user.refresh_from_db()
    assert plan_closed_by_nameless_user.closed_by_name == "nameless@example.com"
    assert plan_closed_by_nameless_user.closed_by_job_title == "Finance Officer"
    assert plan_closed_by_nameless_user.closed_by_job_title_source == "USER_RECORD"


def test_copy_closed_by_arrange_plan_with_ad_snapshot_act_migrate_assert_snapshot_kept(
    plan_closed_with_ad_snapshot: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps, schema_editor=None)

    plan_closed_with_ad_snapshot.refresh_from_db()
    assert plan_closed_with_ad_snapshot.closed_by_name == "Old Name"
    assert plan_closed_with_ad_snapshot.closed_by_job_title == "Old Title"
    assert plan_closed_with_ad_snapshot.closed_by_job_title_source == "AD"


def test_copy_closed_by_arrange_plan_not_closed_act_migrate_assert_left_empty(
    plan_not_closed: PaymentPlan,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps, schema_editor=None)

    plan_not_closed.refresh_from_db()
    assert plan_not_closed.closed_by_name == ""
    assert plan_not_closed.closed_by_job_title == ""
    assert plan_not_closed.closed_by_job_title_source == ""


def test_copy_closed_by_arrange_instruction_without_snapshot_act_migrate_assert_user_record_copied(
    instruction_closed_without_snapshot: FollowUpInstruction,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps, schema_editor=None)

    instruction_closed_without_snapshot.refresh_from_db()
    assert instruction_closed_without_snapshot.closed_by_name == "Jan Kowalski"
    assert instruction_closed_without_snapshot.closed_by_job_title == "Programme Officer"
    assert instruction_closed_without_snapshot.closed_by_job_title_source == "USER_RECORD"
