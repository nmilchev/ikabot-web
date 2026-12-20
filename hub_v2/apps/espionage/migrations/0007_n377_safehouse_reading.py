import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0028_market_reserve_pct'),
        ('espionage', '0006_spyreport_action_job'),
    ]

    operations = [
        migrations.CreateModel(
            name='SafehouseReading',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('city_id', models.CharField(max_length=32)),
                ('city_name', models.CharField(blank=True, default='', max_length=128)),
                ('groups', models.JSONField(default=list)),
                ('read_at', models.DateTimeField()),
                ('game_account', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='safehouse_readings', to='accounts.gameaccount')),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('game_account', 'city_id'), name='safehouse_reading_once')],
            },
        ),
    ]
