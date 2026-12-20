import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0028_market_reserve_pct'),
        ('diplomacy', '0004_n334_pair_result'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlayerInteraction',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('server_id', models.CharField(max_length=32)),
                ('target_player_id', models.CharField(max_length=32)),
                ('target_name', models.CharField(blank=True, default='', max_length=128)),
                ('kind', models.CharField(choices=[('spy', 'Espionagem'), ('attack', 'Ataque'), ('pillage', 'Saque'), ('piracy', 'Pirataria'), ('trade', 'Comércio'), ('transport', 'Transporte'), ('other', 'Outra'), ('refused', 'Recusada pelo jogo')], default='other', max_length=16)),
                ('started_at', models.DateTimeField()),
                ('ended_at', models.DateTimeField(blank=True, null=True)),
                ('until', models.DateTimeField()),
                ('job_id', models.UUIDField(blank=True, null=True)),
                ('message', models.CharField(blank=True, default='', max_length=255)),
                ('game_account', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='player_interactions', to='accounts.gameaccount')),
            ],
            options={
                'ordering': ['-started_at'],
                'indexes': [models.Index(fields=['server_id', 'target_player_id', 'ended_at'], name='interaction_open_idx')],
            },
        ),
    ]
