"""Templos e Fé (N-141): every island with one of our temples — the miracle, the faith and our priests in every
account — and the two things to do about it: balance the islands to 100% faith, or read the temples again."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic import TemplateView

from apps.accounts.models import GameAccount
from apps.game.services import miracle_rules
from apps.game.services.shrine import shrines_for_organization
from apps.orgs.views import can_change
from apps.jobs.services.eligibility import enabled_game_accounts
from apps.game.services.temples import (attach_miracle_timers, balance_jobs, faith_settings, islands_for_organization,
                                       plan_faith, projected_faith, save_faith_settings)


def _reserve(value) -> int:
    """Free citizens each city keeps out of the priests (they keep paying gold)."""
    try:
        return max(0, min(100000, int(value or 0)))
    except (TypeError, ValueError):
        return 0


class TemplesView(LoginRequiredMixin, TemplateView):
    template_name = "game/temples.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        reserve = _reserve(self.request.GET.get("reserva"))
        islands = islands_for_organization()
        attach_miracle_timers(islands)                     # N-148
        cards = []
        for island in islands:
            planned = plan_faith(island, reserve=reserve)
            changes = [t for t in island.own if t.target is not None and t.target != t.priests]
            cards.append({
                "short": island.short_priests if planned else 0,
                # what holds the island back: free citizens somewhere, or only full temples
                "short_by_people": any(t.limit == "populacao" for t in island.own),
                "unread": sum(1 for t in island.own if not t.max_priests),
                "citizens_used": sum(t.citizens_used for t in island.own),
                "free": sum(t.free_citizens for t in island.own if t.max_priests),
                "island": island,
                "planned": planned,
                "changes": changes,
                "delta": sum(t.target - t.priests for t in changes),
                "projected": projected_faith(island) if planned else None,
                "others_pct": min(100, island.others_share + island.base_share),
                "own_pct": max(0, min(100 - min(100, island.others_share + island.base_share), island.own_share)),
            })
        ctx["cards"] = cards
        ctx["shrines"] = shrines_for_organization()          # N-143
        ctx["reserve"] = reserve
        ctx["faith"] = faith_settings(getattr(self.request, "organization", None))      # N-165
        ctx["rules"] = miracle_rules.rules_for(getattr(self.request, "organization", None))
        org = getattr(self.request, "organization", None)
        prefs = ctx["rules"].get("speed_by_character", {})
        ctx["speed_choices"] = [
            (ga, prefs.get(str(ga.pk), {}))
            for ga in GameAccount.objects.filter(enabled_game_accounts(), account__organization=org)
            .select_related("account__node").order_by("name", "server_id")
        ] if org else []
        ctx["speed_profiles"] = {str(ga.pk): {"shipment": rule.get("shipment", "inherit"),
                                                     "raid": bool(rule.get("raid"))}
                                 for ga, rule in ctx["speed_choices"]}
        ctx["speed_ga"] = self.request.GET.get("ga") if self.request.GET.get("ga") in ctx["speed_profiles"] else next(iter(ctx["speed_profiles"]), "")
        ctx["can_change_rules"] = can_change(self.request)
        ctx["rule_cards"] = [
            {"key": "attack", "title": "Ataque chegando", "miracles": "Templo de Atena + Forja de Hefesto",
             "when": "Saque ou ocupação a caminho de uma cidade sua (assalto pirata não conta).",
             "images": ["worldintel/athena.png", "worldintel/hephaestus.png"]},
            {"key": "losing", "title": "Perdendo a defesa", "miracles": "Colosso",
             "when": "Combate numa cidade sua com mais perdas suas que do atacante.",
             "images": ["worldintel/colossus.png"]},
        ]
        ctx["short_islands"] = sum(1 for c in cards if c["short"])
        ctx["to_balance"] = sum(1 for c in cards if c["changes"])
        ctx["accounts"] = len({t.game_account_id for i in islands for t in i.own})
        return ctx

    def post(self, request, *args, **kwargs):
        action = request.POST.get("action")
        if action == "speed_override":
            from django.shortcuts import get_object_or_404
            from apps.accounts.services.agent_versions import parse_version
            from uuid import UUID
            if not can_change(request) or not getattr(request, "organization", None):
                raise Http404
            try:
                pk = UUID(request.POST.get("ga", ""))
            except ValueError:
                raise Http404
            ga = get_object_or_404(GameAccount.objects.filter(enabled_game_accounts()),
                                   pk=pk, account__organization=request.organization)
            shipment = request.POST.get("shipment")
            if shipment not in ("inherit", "on", "off"):
                raise Http404
            raid = request.POST.get("raid") == "on"
            miracle_rules.save_speed_override(request.organization, ga.pk, shipment, raid)
            messages.success(request, f"Regras de velocidade de {ga.name} salvas.")
            if raid and (parse_version(getattr(ga.account.node, "agent_version", "")) or ()) < (0, 8, 0):
                messages.warning(request, "Para ativar Poseidon nos saques, atualize o agente para 0.8.0 ou superior.")
            return redirect(reverse("game:temples") + f"?ga={ga.pk}#velocidade")
        if action in ("rules", "defense_rules", "shipping_rules"):
            if not can_change(request) or getattr(request, "organization", None) is None:
                raise Http404()
            miracle_rules.save_rules(request.organization, request.POST, section=action)
            messages.success(request, "Regras dos milagres salvas.")
        elif action == "auto_faith":
            if not can_change(request) or getattr(request, "organization", None) is None:
                raise Http404()
            on = request.POST.get("auto_faith") in ("1", "on", "true")
            save_faith_settings(request.organization, auto=on, reserve=_reserve(request.POST.get("faith_reserve")))
            messages.success(request, "Fé em 100% ligada: depois de cada leitura dos templos as ilhas abaixo de 100% "
                                      "recebem mais sacerdotes." if on else "Fé em 100% desligada.")
        elif action == "balance":
            key = request.POST.get("island") or ""
            reserve = _reserve(request.POST.get("reserva"))
            islands = [i for i in islands_for_organization() if not key or i.key == key]
            created = balance_jobs(islands, reserve=reserve, created_by=request.user)
            if created:
                messages.success(request, f"Equilíbrio pedido: {created} job{'s' if created != 1 else ''} de sacerdotes.")
            else:
                messages.info(request, "Nada a mudar: as ilhas já estão no ponto.")
        elif action == "refresh":
            from apps.jobs.services.workflows import create_job_with_workflow

            created = 0
            account_ids = {t.game_account_id for i in islands_for_organization() for t in i.own}
            for ga in GameAccount.objects.filter(enabled_game_accounts(), pk__in=account_ids).select_related("account__node"):
                create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node, action_code=35,
                                         inputs={"target_mode": "keep"}, status="queued", created_by=request.user,
                                         trigger_type="manual")
                created += 1
            messages.success(request, f"Leitura dos templos pedida para {created} conta{'s' if created != 1 else ''}.")
        if action == "balance" and _reserve(request.POST.get("reserva")):
            return redirect(f"{reverse('game:temples')}?reserva={_reserve(request.POST.get('reserva'))}")
        return redirect("game:temples")
