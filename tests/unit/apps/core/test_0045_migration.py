from importlib import import_module

from django.apps import apps as django_apps
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
import pytest

from extras.test_utils.factories import UserFactory
from hope.models import User

migration = import_module("hope.apps.core.migrations.0045_migration")

pytestmark = pytest.mark.django_db


@pytest.fixture
def user_with_saved_query() -> User:
    user = UserFactory()
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE explorer_query "
            "(id serial PRIMARY KEY, "
            "created_by_user_id uuid REFERENCES account_user (id) DEFERRABLE INITIALLY DEFERRED)"
        )
        cursor.execute("CREATE TABLE explorer_querylog (id serial PRIMARY KEY, query_id int REFERENCES explorer_query)")
        cursor.execute("INSERT INTO explorer_query (created_by_user_id) VALUES (%s)", [user.pk])
    # Settles the deferred foreign key, as if the row came from an earlier transaction.
    connection.check_constraints()
    return user


@pytest.fixture
def migration_history() -> None:
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS django_migrations "
            "(id bigserial PRIMARY KEY, app varchar(255), name varchar(255), applied timestamptz)"
        )
        cursor.execute(
            "INSERT INTO django_migrations (app, name, applied) "
            "VALUES ('explorer', '0001_initial', now()), ('other_app', '0001_initial', now())"
        )


@pytest.fixture
def group_with_explorer_permission() -> Group:
    content_type = ContentType.objects.create(app_label="explorer", model="query")
    explorer_permission = Permission.objects.create(
        content_type=content_type, codename="view_query", name="Can view query"
    )
    group = Group.objects.create(name="Admins")
    group.permissions.set([explorer_permission, Permission.objects.get(codename="view_group")])
    return group


def test_tables_are_dropped_and_query_author_can_be_deleted(
    user_with_saved_query: User, migration_history: None
) -> None:
    with connection.schema_editor() as schema_editor:
        migration.drop_explorer_tables(django_apps, schema_editor)

    user_with_saved_query.delete()
    connection.check_constraints()
    assert [table for table in connection.introspection.table_names() if table.startswith("explorer_")] == []


def test_only_explorer_migration_history_is_removed(migration_history: None) -> None:
    with connection.schema_editor() as schema_editor:
        migration.drop_explorer_tables(django_apps, schema_editor)

    with connection.cursor() as cursor:
        cursor.execute("SELECT app FROM django_migrations WHERE app IN ('explorer', 'other_app')")
        assert cursor.fetchall() == [("other_app",)]


def test_only_explorer_permissions_are_removed(group_with_explorer_permission: Group) -> None:
    migration.drop_explorer_permissions(django_apps, None)

    assert list(group_with_explorer_permission.permissions.values_list("codename", flat=True)) == ["view_group"]
    assert not ContentType.objects.filter(app_label="explorer").exists()
