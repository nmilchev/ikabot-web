import django_filters

from apps.accounts.models import GameAccount

from .models import SpyReport
from apps.jobs.services.eligibility import enabled_game_accounts

MISSION_CHOICES = [
    (1,  "Enviar espião"),
    (3,  "Nível de pesquisa"),
    (5,  "Inspecionar armazém"),
    (6,  "Guarnição militar"),
    (7,  "Tropas e frotas"),
    (8,  "Chamar espião"),
    (10, "Observar comunicação"),
    (21, "Ver estado"),
    (23, "Produção militar"),
    (24, "Cargo na aliança"),
    (25, "Forma de governo"),
    (26, "Invenções"),
    (27, "Colônias"),
]


class SpyReportFilter(django_filters.FilterSet):
    game_account = django_filters.ModelChoiceFilter(
        queryset=GameAccount.objects.filter(enabled_game_accounts()).order_by("name"),
        label="Subconta",
        empty_label="Todas as subcontas",
    )
    target_owner = django_filters.CharFilter(
        lookup_expr="icontains",
        label="Alvo",
    )
    target_city = django_filters.CharFilter(method="filter_target_city", label="Cidade alvo")    # N-343: the raid's link
    mission_id = django_filters.ChoiceFilter(
        choices=MISSION_CHOICES,
        label="Tipo de missão",
        empty_label="Todas as missões",
    )
    result = django_filters.CharFilter(
        field_name="result_status",
        lookup_expr="icontains",
        label="Resultado",
    )

    class Meta:
        model = SpyReport
        fields = ["game_account", "target_owner", "target_city", "mission_id", "result"]

    def filter_target_city(self, queryset, name, value):
        """The city's id in the game (the raid's link) or part of its name."""
        value = (value or "").strip()
        if not value:
            return queryset
        if value.isdigit():
            return queryset.filter(target_city_id=value)
        return queryset.filter(target_city_name__icontains=value)
