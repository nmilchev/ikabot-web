from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0023_host_component_usage"),
    ]

    operations = [
        migrations.AddField(
            model_name="gameaccount",
            name="login_blocked_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="gameaccount",
            name="login_block_kind",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
    ]
