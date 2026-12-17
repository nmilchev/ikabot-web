from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0026_n356_surplus_swap"),
    ]

    operations = [
        migrations.AddField(model_name="gameaccount", name="rest_enabled", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="gameaccount", name="rest_every_min_hours", field=models.PositiveSmallIntegerField(default=24)),
        migrations.AddField(model_name="gameaccount", name="rest_every_max_hours", field=models.PositiveSmallIntegerField(default=48)),
        migrations.AddField(model_name="gameaccount", name="rest_length_min_hours", field=models.PositiveSmallIntegerField(default=4)),
        migrations.AddField(model_name="gameaccount", name="rest_length_max_hours", field=models.PositiveSmallIntegerField(default=8)),
        migrations.AddField(model_name="gameaccount", name="rest_next_at", field=models.DateTimeField(blank=True, help_text="When the next rest may begin.", null=True)),
        migrations.AddField(model_name="gameaccount", name="rest_started_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="gameaccount", name="rest_until", field=models.DateTimeField(blank=True, help_text="While in the future, no login and the jobs wait.", null=True)),
        migrations.AddField(model_name="gameaccount", name="rest_note", field=models.CharField(blank=True, default="", help_text="Why the last rest was put off.", max_length=160)),
        migrations.AddField(model_name="gameaccount", name="rest_log", field=models.JSONField(blank=True, default=list, help_text="Last rests: start, end, who woke it.")),
    ]
