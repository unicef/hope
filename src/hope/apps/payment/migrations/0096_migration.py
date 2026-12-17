from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("payment", "0095_migration"),
    ]

    operations = [
        migrations.AddField(
            model_name="approvalprocess",
            name="sent_for_closure_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="approvalprocess",
            name="sent_for_closure_date",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="approvalprocess",
            name="sent_for_closure_by_name",
            field=models.CharField(blank=True, default="", max_length=301),
        ),
        migrations.AddField(
            model_name="approvalprocess",
            name="sent_for_closure_by_job_title",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="approvalprocess",
            name="sent_for_closure_by_job_title_source",
            field=models.CharField(
                blank=True,
                choices=[("AD", "Active Directory"), ("USER_RECORD", "User record")],
                default="",
                max_length=16,
            ),
        ),
    ]
