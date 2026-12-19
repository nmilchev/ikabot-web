from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("worldintel", "0008_ip_sharing_mark")]
    operations = [
        migrations.AddField(
            model_name="worlddumpisland", name="refreshed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
