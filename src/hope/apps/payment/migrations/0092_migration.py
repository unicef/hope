from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payment", "0091_migration"),
    ]

    operations = [
        migrations.AddField(
            model_name="followupinstruction",
            name="exchange_rate_last_changed_on",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="paymentplan",
            name="exchange_rate_last_changed_on",
            field=models.DateField(blank=True, null=True),
        ),
    ]
