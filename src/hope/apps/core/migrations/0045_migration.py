from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

# django-sql-explorer is uninstalled, so Django no longer clears its foreign keys to users: a user
# with a saved query or a query log could not be deleted while these tables exist.
EXPLORER_TABLES = (
    "explorer_queryfavorite",
    "explorer_querylog",
    "explorer_query",
    "explorer_promptlog",
    "explorer_tabledescription",
    "explorer_databaseconnection",
    "explorer_explorervalue",
)


def drop_explorer_tables(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    schema_editor.execute(f"DROP TABLE IF EXISTS {', '.join(EXPLORER_TABLES)}")
    # Without its history, a rollback to a release with the explorer creates the tables again.
    schema_editor.execute("DELETE FROM django_migrations WHERE app = 'explorer'")


def drop_explorer_permissions(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    ContentType = apps.get_model("contenttypes", "ContentType")
    # Takes the explorer permissions, and their assignments to groups and users, with it.
    ContentType.objects.filter(app_label="explorer").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0044_migration"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.RunPython(drop_explorer_tables, migrations.RunPython.noop),
        migrations.RunPython(drop_explorer_permissions, migrations.RunPython.noop),
    ]
