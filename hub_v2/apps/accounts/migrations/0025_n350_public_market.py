from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0024_n337_login_hold")]

    operations = [
        migrations.AddField(
            model_name="gameaccount",
            name="open_for_public_market",
            field=models.BooleanField(
                default=False,
                help_text="Construction plans buy missing resources from other players' offers (general market).",
            ),
        ),
        migrations.AddField(
            model_name="gameaccount",
            name="public_market_max_price",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Highest gold per unit paid in the general market (0 = the cheapest offer, any price).",
            ),
        ),
    ]
