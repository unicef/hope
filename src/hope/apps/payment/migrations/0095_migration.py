from django.db import migrations, models

JOB_TITLE_SOURCE_CHOICES = [("AD", "Active Directory"), ("USER_RECORD", "User record")]


def copy_closed_by_from_user_record(apps, schema_editor):
    """Prefill the `closed_by_name`, `closed_by_job_title`, and `closed_by_job_title_source` columns from the current user record."""
    user_model = apps.get_model("account", "User")
    for model_name in ("PaymentPlan", "FollowUpInstruction"):
        pending = apps.get_model("payment", model_name).objects.filter(
            closed_by__isnull=False, closed_by_job_title_source=""
        )
        for user in user_model.objects.filter(pk__in=pending.values("closed_by_id")):
            pending.filter(closed_by=user).update(
                closed_by_name=f"{user.first_name} {user.last_name}".strip() or user.email or user.username,
                closed_by_job_title=user.job_title,
                closed_by_job_title_source="USER_RECORD",
            )


class Migration(migrations.Migration):
    dependencies = [
        ("payment", "0094_migration"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentplan",
            name="closed_by_name",
            field=models.CharField(blank=True, default="", max_length=301),
        ),
        migrations.AddField(
            model_name="paymentplan",
            name="closed_by_job_title",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="paymentplan",
            name="closed_by_job_title_source",
            field=models.CharField(blank=True, choices=JOB_TITLE_SOURCE_CHOICES, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="followupinstruction",
            name="closed_by_name",
            field=models.CharField(blank=True, default="", max_length=301),
        ),
        migrations.AddField(
            model_name="followupinstruction",
            name="closed_by_job_title",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="followupinstruction",
            name="closed_by_job_title_source",
            field=models.CharField(blank=True, choices=JOB_TITLE_SOURCE_CHOICES, default="", max_length=16),
        ),
        migrations.RunPython(copy_closed_by_from_user_record, migrations.RunPython.noop),
    ]
