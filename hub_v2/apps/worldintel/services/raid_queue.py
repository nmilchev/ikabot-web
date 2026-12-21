"""One active target per character in a confirmed batch. Waiting targets own no ships."""
from django.db import transaction

from apps.accounts.models import GameAccount
from apps.accounts.services.agent_versions import parse_version
from apps.jobs.models import Job
from apps.jobs.services.raid_ships import ACTIVE, _inputs


def queue_errors(rows, organization):
    ids = {r["account"]["ga_id"] for r in rows}
    errors = [f'{r["target"]["name"]} — {", ".join(r["missing"])}' for r in rows if r["missing"]]
    chars = GameAccount.objects.filter(account__organization=organization, pk__in=ids).select_related("account__node")
    if len(chars) != len(ids):
        errors.append("Personagem indisponível.")
    for ga in chars:
        if (parse_version(ga.account.node.agent_version) or ()) < (0, 10, 0):
            errors.append(f"{ga.name} precisa do agente 0.10.0 para executar em fila.")
    return errors


@transaction.atomic
def start_queues(rows, organization):
    from apps.telegram.api.webhook import _create_raid_job
    groups = {}
    for row in rows:
        t = row["target"]
        groups.setdefault(row["account"]["ga_id"], []).append({
            "city": str(t["city_id"]), "island": str(t["island_id"]), "owner": str(t["owner_id"] or ""),
            "name": t["name"], "source": row["source"]})
    locked = list(GameAccount.objects.select_for_update().filter(
        account__organization=organization, pk__in=groups).order_by("pk"))
    if len(locked) != len(groups):
        return [], ["Personagem indisponível."]
    active = Job.objects.filter(game_account_id__in=groups, action_code=1008, status__in=ACTIVE)
    for ga, raw in active.values_list("game_account_id", "inputs_json"):
        d = _inputs(raw)
        if d.get("raid_queue") or d.get("raid_position") or any(
                t["city"] == str(d.get("target_city_id")) for t in groups[str(ga)]):
            return [], ["Já há uma fila ou um saque desse alvo em andamento. Atualize a lista."]
    created = []
    for ga, targets in groups.items():
        first = targets[0]
        ok, msg = _create_raid_job(first["city"], first["island"], ga, source_city_id=first["source"],
                                   raid_queue=targets[1:])
        if not ok:
            transaction.set_rollback(True)
            return [], [msg]
        created.append(msg)
    return created, []


def advance(job, current):
    """Rebuild an order from the stored confirmation, never from the agent's proposed target."""
    from apps.telegram.api.webhook import _prepare_raid
    from .targets import raid_targets
    ga = job.game_account
    queue = current.get("raid_queue") or []
    if not queue or not ga:
        raise ValueError("Fila sem próximo alvo.")
    item = queue[0]
    result = raid_targets(ga.account.organization, ga.server_id, min_total=0, city_ids=[item["city"]])
    target = next((t for t in result["targets"] if str(t["city_id"]) == item["city"]), None)
    if (not target or target["multi"] or target["ignore_reasons"]
            or str(target["island_id"]) != item["island"] or str(target["owner_id"] or "") != item["owner"]
            or not any(a["ga_id"] == str(ga.pk) and any(c["city_id"] == item["source"] for c in a["cities"])
                       for a in target["accounts"])):
        raise ValueError("Fila interrompida. Confira o relatório, o alvo e a origem antes de continuar.")
    ok, prepared = _prepare_raid(item["city"], item["island"], str(ga.pk), item["source"])
    if not ok:
        raise ValueError(prepared)
    data = prepared[1]
    if current.get("raid_policy"):
        data["raid_policy"] = current["raid_policy"]
    return {**data, "raid_queue": queue[1:], "raid_position": current["raid_position"] + 1}
