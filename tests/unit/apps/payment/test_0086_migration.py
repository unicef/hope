import importlib
from types import SimpleNamespace
from typing import Any

from django.apps import apps
import pytest

from extras.test_utils.factories import PaymentListFactory, UserFactory
from hope.models import PaymentList, User

pytestmark = pytest.mark.django_db

migration_module = importlib.import_module("hope.apps.payment.migrations.0086_migration")


@pytest.fixture
def apps_with_0086_names() -> SimpleNamespace:
    """Today's models under the names 0086 uses for them: its PaymentPlan is now PaymentList."""
    names_in_0086 = {"PaymentPlan": "PaymentList"}
    return SimpleNamespace(
        get_model=lambda app_label, model_name: apps.get_model(app_label, names_in_0086.get(model_name, model_name))
    )


@pytest.fixture
def user() -> User:
    return UserFactory(
        first_name="Jan", last_name="Kowalski", email="jan.kowalski@example.com", job_title="Programme Officer"
    )


@pytest.fixture
def nameless_user() -> User:
    return UserFactory(first_name="", last_name="", email="nameless@example.com", job_title="Finance Officer")


@pytest.fixture
def plan_closed_without_snapshot(user: User) -> PaymentList:
    return PaymentListFactory(status=PaymentList.Status.CLOSED, closed_by=user)


@pytest.fixture
def plan_closed_by_nameless_user(nameless_user: User) -> PaymentList:
    return PaymentListFactory(status=PaymentList.Status.CLOSED, closed_by=nameless_user)


@pytest.fixture
def plan_closed_with_ad_snapshot(user: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.CLOSED,
        closed_by=user,
        closed_by_name="Old Name",
        closed_by_job_title="Old Title",
        closed_by_job_title_source="AD",
    )


@pytest.fixture
def plan_not_closed() -> PaymentList:
    return PaymentListFactory(status=PaymentList.Status.FINISHED, closed_by=None)


def test_copy_closed_by_arrange_plan_without_snapshot_act_migrate_assert_user_record_copied(
    apps_with_0086_names: SimpleNamespace,
    plan_closed_without_snapshot: PaymentList,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps_with_0086_names, schema_editor=None)

    plan_closed_without_snapshot.refresh_from_db()
    assert plan_closed_without_snapshot.closed_by_name == "Jan Kowalski"
    assert plan_closed_without_snapshot.closed_by_job_title == "Programme Officer"
    assert plan_closed_without_snapshot.closed_by_job_title_source == "USER_RECORD"


def test_copy_closed_by_arrange_user_without_names_act_migrate_assert_email_as_name(
    apps_with_0086_names: SimpleNamespace,
    plan_closed_by_nameless_user: PaymentList,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps_with_0086_names, schema_editor=None)

    plan_closed_by_nameless_user.refresh_from_db()
    assert plan_closed_by_nameless_user.closed_by_name == "nameless@example.com"
    assert plan_closed_by_nameless_user.closed_by_job_title == "Finance Officer"
    assert plan_closed_by_nameless_user.closed_by_job_title_source == "USER_RECORD"


def test_copy_closed_by_arrange_plan_with_ad_snapshot_act_migrate_assert_snapshot_kept(
    apps_with_0086_names: SimpleNamespace,
    plan_closed_with_ad_snapshot: PaymentList,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps_with_0086_names, schema_editor=None)

    plan_closed_with_ad_snapshot.refresh_from_db()
    assert plan_closed_with_ad_snapshot.closed_by_name == "Old Name"
    assert plan_closed_with_ad_snapshot.closed_by_job_title == "Old Title"
    assert plan_closed_with_ad_snapshot.closed_by_job_title_source == "AD"


def test_copy_closed_by_arrange_plan_not_closed_act_migrate_assert_left_empty(
    apps_with_0086_names: SimpleNamespace,
    plan_not_closed: PaymentList,
) -> None:
    migration_module.copy_closed_by_from_user_record(apps_with_0086_names, schema_editor=None)

    plan_not_closed.refresh_from_db()
    assert plan_not_closed.closed_by_name == ""
    assert plan_not_closed.closed_by_job_title == ""
    assert plan_not_closed.closed_by_job_title_source == ""


def test_copy_closed_by_arrange_plans_of_two_users_act_migrate_assert_one_update_per_user(
    apps_with_0086_names: SimpleNamespace,
    plan_closed_without_snapshot: PaymentList,
    plan_closed_by_nameless_user: PaymentList,
    django_assert_num_queries: Any,
) -> None:
    with django_assert_num_queries(3):
        migration_module.copy_closed_by_from_user_record(apps_with_0086_names, schema_editor=None)

    plan_closed_without_snapshot.refresh_from_db()
    plan_closed_by_nameless_user.refresh_from_db()
    assert plan_closed_without_snapshot.closed_by_job_title_source == "USER_RECORD"
    assert plan_closed_by_nameless_user.closed_by_job_title_source == "USER_RECORD"
