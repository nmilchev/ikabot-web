import django_filters

from apps.accounts.models import GameAccount

from .models import DiplomacyMessage
from apps.jobs.services.eligibility import enabled_game_accounts


class DiplomacyMessageFilter(django_filters.FilterSet):
    game_account = django_filters.ModelChoiceFilter(
        queryset=GameAccount.objects.filter(enabled_game_accounts()).order_by("name"),
        label="Subconta",
        empty_label="Todas as subcontas",
    )
    status = django_filters.ChoiceFilter(
        choices=[("", "Todos os status")] + DiplomacyMessage.STATUS_CHOICES,
        label="Status",
        empty_label=None,
    )
    sender = django_filters.CharFilter(
        lookup_expr="icontains",
        label="Remetente",
    )

    class Meta:
        model = DiplomacyMessage
        fields = ["game_account", "status", "sender"]
