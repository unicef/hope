from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payment", "0083_migration"),
    ]

    operations = [
        migrations.AddField(
            model_name="accountattachment",
            name="extra",
            field=models.BooleanField(
                default=False,
                help_text="Supporting file for people to review. Automated checks skip it, as it is not the account number.",
            ),
        ),
    ]
