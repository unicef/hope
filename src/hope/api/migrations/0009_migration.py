# Generated manually for hope-api-auth APILogEntry replacement (transparent, no data loss).

from django.db import migrations


def copy_api_log_entries(apps, schema_editor):
    cursor = schema_editor.connection.cursor()
    cursor.execute(
        """
        INSERT INTO hope_api_auth_apilogentry (id, timestamp, url, method, status_code, token_id)
        SELECT id, timestamp, url, method, status_code, token_id
        FROM api_apilogentry
        WHERE NOT EXISTS (
            SELECT 1 FROM hope_api_auth_apilogentry t WHERE t.id = api_apilogentry.id
        )
        """
    )
    cursor.execute("SELECT MAX(id) FROM hope_api_auth_apilogentry")
    max_id = cursor.fetchone()[0]
    if max_id is not None:
        cursor.execute(
            "SELECT setval(pg_get_serial_sequence('hope_api_auth_apilogentry', 'id'), %s)",
            [max_id],
        )


def copy_api_log_entries_back(apps, schema_editor):
    cursor = schema_editor.connection.cursor()
    cursor.execute(
        """
        INSERT INTO api_apilogentry (id, timestamp, url, method, status_code, token_id)
        SELECT id, timestamp, url, method, status_code, token_id
        FROM hope_api_auth_apilogentry
        WHERE NOT EXISTS (
            SELECT 1 FROM api_apilogentry t WHERE t.id = hope_api_auth_apilogentry.id
        )
        """
    )
    cursor.execute("SELECT MAX(id) FROM api_apilogentry")
    max_id = cursor.fetchone()[0]
    if max_id is not None:
        cursor.execute(
            "SELECT setval(pg_get_serial_sequence('api_apilogentry', 'id'), %s)",
            [max_id],
        )


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0008_migration"),
        ("hope_api_auth", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(copy_api_log_entries, copy_api_log_entries_back),
        migrations.DeleteModel(
            name="APILogEntry",
        ),
    ]
