"""N-383. Each accepted order can cover a loss only once, even across cities or retries."""
from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import GameAccount
from apps.jobs.models import Job
from apps.jobs.services.raid_ships import _inputs
from apps.jobs.services.workflows import create_job_with_workflow
from core.auth.backends import AgentTokenAuthentication
from core.auth.permissions import IsAgent
from .models import CombatReport, RaidTraining
from .services.intake import _own_side


def maintenance_cities(inputs):
    if inputs.get("mode") != "maintain" or inputs.get("building_type", "troops") != "troops":
        return []
    if inputs.get("maintain_scope") in ("selected_uniform", "selected_custom"):
        return [str(c) for c in inputs.get("city_ids", [])]
    return [str(inputs.get("city_id", ""))]


def consume(need, credit):
    for uid in need.keys() & credit.keys():
        covered = min(need[uid], credit[uid])
        need[uid] -= covered
        credit[uid] -= covered


def record_maintenance(job, inputs, city, units, rejected=False):
    cities = maintenance_cities(inputs)
    if city not in cities:
        return {}
    rows = RaidTraining.objects.filter(game_account_id=job.game_account_id)
    ref = f"maintain:{job.pk}:{city}"
    if rejected:
        # Only return the quantity the game explicitly refused. A timeout is ambiguous.
        receipt = rows.get(reference=ref)
        consume(receipt.units, units)
        receipt.save(update_fields=["units"])
        return {"registered": True}
    receipt, new = rows.get_or_create(game_account_id=job.game_account_id, reference=ref,
                                      defaults={"cities": cities, "units": units})
    return {"registered": new}


def apply_credits(claim, since):
    rows = RaidTraining.objects.filter(game_account_id=claim.game_account_id,
                                       reference__startswith="maintain:", created_at__gte=since)
    for receipt in rows.order_by("created_at"):
        if claim.cities[0] in receipt.cities:
            consume(claim.units, receipt.units)
            receipt.save(update_fields=["units"])
    claim.units = {uid: n for uid, n in claim.units.items() if n}
    claim.save(update_fields=["units"])


def settle(job, inputs, combat_id, returning=0):
    ga = job.game_account
    source = str(inputs.get("_source_city_id") or "")
    policy = (inputs.get("raid_policy") or {}).get("replenish")
    if job.action_code != 1008 or inputs.get("_phase") != "check_battle" or policy not in ("maintain", "all"):
        return {}
    report = CombatReport.objects.filter(game_account=ga, combat_id=combat_id, combat_type="land",
                                         target_city_id=inputs.get("target_city_id"), finished=True).first()
    if not report:
        return {"retry": True, "reason": "Aguardando relatório final."}
    if report.source_city_id and report.source_city_id != source:
        return {"reason": "Origem diferente da viagem."}
    if not _own_side(report.attacker_name, ga.name) or "," in report.attacker_name:
        return {"reason": "Relatório final individual do atacante não confirmado."}
    if str(combat_id) in inputs.get("_previous_reports", []) or "_previous_reports" not in inputs:
        return {"reason": "Não foi possível vincular o relatório a esta viagem."}
    sent = inputs.get("units", {})
    losses = {str(k): int(v) for k, v in report.attacker_losses.items() if int(v) > 0}
    if any(n > int(sent.get(k, 0)) for k, n in losses.items()):
        return {"reason": "Sem baixas individuais compatíveis com o envio."}
    if not losses and not returning:
        return {"reason": "Nenhuma baixa confirmada."}
    rows = RaidTraining.objects.filter(game_account=ga)
    ref = f"combat:{combat_id}"
    claim, new = rows.get_or_create(game_account=ga, reference=ref, defaults={"cities": [source], "units": losses})
    if not new:
        return {"reason": "Combate já processado."}
    if returning > 0:
        claim.survivors = {uid: int(n) - losses.get(uid, 0) for uid, n in sent.items() if int(n) > losses.get(uid, 0)}
        claim.returning_until = timezone.now() + timedelta(seconds=returning)
        claim.save(update_fields=["survivors", "returning_until"])
    if not losses:
        return {"reason": "Nenhuma baixa confirmada."}
    if policy == "maintain":
        count = 0
        # Let the survivors return before counting stationed units.
        due = timezone.now() + timedelta(seconds=max(300, (returning or int(inputs.get("_travel_seconds") or 0)) + 300))
        for loop in Job.objects.filter(game_account=ga, action_code=1005, status="scheduled", scheduled_for__gt=due):
            if source in maintenance_cities(_inputs(loop.inputs_json)):
                count += Job.objects.filter(pk=loop.pk, status="scheduled", scheduled_for__gt=due).update(scheduled_for=due)
        return {"reason": f"Manter até a meta. Verificações antecipadas: {count}."}
    # job.created_at is when this check was scheduled, not when it eventually ran.
    since = inputs.get("_raid_started") or job.created_at
    apply_credits(claim, since)
    if claim.units:
        create_job_with_workflow(account=ga.account, game_account=ga, node=job.node, action_code=1005,
                                 inputs={"mode": "once", "city_id": source, "building_type": "troops",
                                         "units": claim.units, "raid_replacement": ref},
                                 status="queued", source_job=job, trigger_type="agent_spawn")
    return {"reason": f"Baixas a repor após descontar o Manter: {claim.units or 'nenhuma'}."}


class RaidTrainingView(APIView):
    authentication_classes = [AgentTokenAuthentication]
    permission_classes = [IsAgent]

    @transaction.atomic
    def post(self, request, job_id):
        job = get_object_or_404(Job.objects, pk=job_id, node_id=request.agent_node_id,
                                game_account__account__node_id=request.agent_node_id, status="running")
        GameAccount.objects.select_for_update().get(pk=job.game_account_id)
        inputs = _inputs(job.inputs_json)
        data = request.data
        if job.action_code == 1008:
            if not str(data.get("combat_id", "")).isdigit():
                return Response(status=400)
            returning = data.get("returning", 0)
            if type(returning) is not int or not 0 <= returning <= 7 * 86400:
                return Response(status=400)
            return Response(settle(job, inputs, int(data["combat_id"]), returning))
        if job.action_code != 1005:
            return Response(status=400)
        units = data.get("units", {})
        if not isinstance(units, dict) or any(not str(k).isdigit() or type(v) is not int or not 0 < v < 10**7
                                              for k, v in units.items()):
            return Response(status=400)
        ref = inputs.get("raid_replacement")
        if not ref:
            return Response(record_maintenance(job, inputs, str(data.get("city_id")), units, data.get("rejected") is True))
        rows = RaidTraining.objects.filter(game_account_id=job.game_account_id)
        claim = get_object_or_404(rows, reference=ref)
        if claim.cities != [str(inputs.get("city_id"))] or not ref.startswith("combat:"):
            return Response(status=400)
        # Cover orders placed after the report, even if the replacement waited for resources.
        apply_credits(claim, claim.created_at)
        # Debit before talking to the game. An ambiguous timeout must not issue the order twice.
        if units:
            allowed = {k: min(n, claim.units.get(k, 0)) for k, n in units.items() if claim.units.get(k)}
            consume(claim.units, allowed.copy())
            claim.save(update_fields=["units"])
            return Response({"order": allowed, "pending": any(claim.units.values())})
        return Response({"remaining": {k: n for k, n in claim.units.items() if n}})
