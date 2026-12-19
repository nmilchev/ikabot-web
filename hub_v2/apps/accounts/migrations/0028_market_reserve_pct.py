from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0027_n361_rest")]

    operations = [
        migrations.AddField(model_name="gameaccount", name="market_min_stock_pct", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="gameaccount", name="market_min_gold_pct", field=models.BooleanField(default=False)),
    ]
