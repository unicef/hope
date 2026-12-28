# Generated manually for hope-api-auth integration (transparent, no data loss).

from datetime import datetime, time as dt_time

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone
from django.utils.timezone import get_default_timezone, make_aware


def backfill_apitoken_created(apps, schema_editor):
    APIToken = apps.get_model("api", "APIToken")
    tz = get_default_timezone()
    for token in APIToken.objects.exclude(valid_from__isnull=True).only("id", "valid_from").iterator():
        created = make_aware(datetime.combine(token.valid_from, dt_time.min), tz)
        APIToken.objects.filter(pk=token.pk).update(created=created)


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0007_migration"),
    ]

    operations = [
        migrations.AddField(
            model_name="apitoken",
            name="created",
            field=models.DateTimeField(default=django.utils.timezone.now, verbose_name="Created"),
        ),
        migrations.RunPython(backfill_apitoken_created, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="apilogentry",
            name="token",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="api_log_entries",
                to=settings.HOPE_API_AUTH_APITOKEN_MODEL,
            ),
        ),
    ]
