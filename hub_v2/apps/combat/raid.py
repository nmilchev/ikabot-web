"""Character-specific automatic raid rules (N-383)."""
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from apps.accounts.models import GameAccount
from apps.game.models import AccountSnapshot
from apps.jobs.services.eligibility import enabled_game_accounts
from .models import RaidFleetPolicy, RaidPolicy
from .services.report_parser import unit_icon, unit_name

ORDER = (303, 308, 302, 315, 319, 305, 306, 307, 304, 313, 301, 312, 309, 311, 310)
DEFAULT = {"303": 30, "305": 6}
REPLENISH = {
    "off": ("Não pedir reposição", "O saque não pede treino"),
    "maintain": ("Usar apenas o Manter", "Até a meta do Manter ativo"),
    "all": ("Repor todas as perdas", "Todas as baixas, sem repetir o que já está no Manter"),
}
SHORTAGE = {
    "wait": ("Aguardar tropas", "Na cidade de origem, até ter o mínimo"),
    "other": ("Procurar outra cidade", "Sai de outra cidade; sem nenhuma, aguarda"),
    "stop": ("Encerrar o saque", "Cancela as viagens que restam"),
}


def troops():
    return [{"id": str(uid), "name": "Espartano" if uid == 319 else unit_name(uid),
             "icon": "game/units/Espartano.png" if uid == 319 else unit_icon(uid)} for uid in ORDER]


class RaidSettingsView(LoginRequiredMixin, View):
    def accounts(self):
        return GameAccount.objects.filter(enabled_game_accounts()).order_by("name", "server_id")

    def get(self, request):
        accounts = list(self.accounts().select_related("raidpolicy", "raidfleetpolicy"))
        ga = request.GET.get("ga")
        server = request.GET.get("server")
        chosen = next((g for g in accounts if str(g.pk) == ga), None)
        if ga and not chosen:
            raise Http404
        chosen = chosen or next((g for g in accounts if g.server_id == server), None) or next(iter(accounts), None)
        profiles = {str(g.pk): {"name": g.name, "custom": hasattr(g, "raidpolicy"), **(g.raidpolicy.payload() if hasattr(g, "raidpolicy") else
                    {"units": DEFAULT, "replenish": "all", "shortage": "wait"})} for g in accounts}
        fleets = {pk: (base or {}).get("max_transporters") or 0 for pk, base in
                  AccountSnapshot.objects.filter(game_account__in=accounts).values_list("game_account_id", "base_snapshot")}
        for g in accounts:
            fleet = getattr(g, "raidfleetpolicy", None)
            profiles[str(g.pk)].update(merchants=fleets.get(g.pk, 0), distribution=getattr(fleet, "distribution_percent", 10),
                                       departure=getattr(fleet, "departure_percent", 90))
        return render(request, "combat/raid.html", {
            "characters": accounts, "chosen": chosen, "profiles": profiles,
            "troops": troops(), "replenish": REPLENISH, "shortage": SHORTAGE,
        })

    def post(self, request):
        data = request.POST
        from uuid import UUID
        try:
            pk = UUID(data.get("ga", ""))
            units = {str(uid): int(data.get(f"unit_{uid}", "0")) for uid in ORDER}
        except ValueError:
            return HttpResponseBadRequest("Personagem ou quantidade inválida.")
        ga = get_object_or_404(self.accounts(), pk=pk)
        # N-403: one save button; each part is written only when it changed, so saving the ships of a character on the
        # agent's own rule does not give it troop rules.
        fleet, army = data.get("save_fleet") == "1", data.get("save_army") == "1"
        if data.get("save_army") == "0" and not fleet and data.get("reset") != "1":
            return redirect(reverse("combat:raid-settings") + f"?ga={ga.pk}")
        if fleet and data.get("reset") != "1":
            value = data.get("distribution", "")
            if not value.isdecimal() or len(value) > 2 or int(value) > 99:
                return HttpResponseBadRequest("Informe um percentual entre 0 e 99.")
            departure = data.get("departure", "")
            if not departure.isdecimal() or len(departure) > 3 or not 1 <= int(departure) <= 100:
                return HttpResponseBadRequest("O mínimo para partir deve ficar entre 1% e 100%.")
            RaidFleetPolicy.objects.update_or_create(game_account=ga, defaults={
                "distribution_percent": int(value), "departure_percent": int(departure)})
            if not army:
                messages.success(request, f"Mercantes de {ga.name} salvos.")
                return redirect(reverse("combat:raid-settings") + f"?ga={ga.pk}")
        if data.get("reset") == "1":
            RaidPolicy.objects.filter(game_account=ga).delete()
            messages.success(request, f"{ga.name} voltou à regra do agente.")
        else:
            if (not any(units.values()) or not all(0 <= n <= 9999 for n in units.values())
                    or data.get("replenish") not in REPLENISH or data.get("shortage") not in SHORTAGE):
                return HttpResponseBadRequest("Confira as tropas e as regras escolhidas.")
            RaidPolicy.objects.update_or_create(game_account=ga, defaults={
                "units": {k: v for k, v in units.items() if v},
                "replenish": data["replenish"], "shortage": data["shortage"],
            })
            messages.success(request, f"Tropas para saque de {ga.name} salvas.")
        return redirect(reverse("combat:raid-settings") + f"?ga={ga.pk}")
