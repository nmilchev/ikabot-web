"""One active target per character in a confirmed batch. Waiting targets own no ships."""
import json
import math

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import GameAccount
from apps.accounts.services.agent_versions import parse_version
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job, Workflow
from apps.jobs.services.raid_ships import ACTIVE, _inputs, active_raids, ship_plan
from apps.espionage.services.travel import human


def capacities(ids):
    active = active_raids(ids)
    result = {}
    for ga, base, percent in AccountSnapshot.objects.filter(game_account_id__in=ids).values_list(
            "game_account_id", "base_snapshot", "game_account__raidfleetpolicy__distribution_percent"):
        raids = active.get(str(ga)) or [{"target": "new", "percent": percent}]
        plan = ship_plan(base or {}, raids)
        result[str(ga)] = plan["share"] * 500
    return result


def estimate(total, trip, capacity, done=0, collected=0):
    if not capacity or not total:
        return "Sem estimativa de carga"
    remaining = math.ceil(max(0, total - collected) / capacity)
    count = min(remaining, max(0, 50 - done))
    duration = human(2 * count * trip) if trip and count else ""
    label = "1 viagem" if count == 1 else f"{count} viagens"
    if count < remaining:
        label += " (limite)"
    return label + (f" · {duration} navegando" if duration else "")


def target_item(row):
    t = row["target"]
    source = next(c for c in row["account"]["cities"] if c["city_id"] == row["source"])
    return {"city": str(t["city_id"]), "island": str(t["island_id"]), "owner": str(t["owner_id"] or ""),
            "name": t["name"] or str(t["city_id"]), "source": row["source"], "origin": source["city"],
            "total": t["total"], "trip": source["trip"]}


def reserve_workflow(ga, item):
    from apps.jobs.services.workflows import create_workflow
    wf = create_workflow(account=ga.account, node=ga.account.node, game_account=ga,
                         action_code=1008, status="waiting",
                         inputs={"city_id": item["city"], "city_name": item["name"]})
    item["workflow"] = str(wf.pk)
    return wf


def edit_pending(job, data, city, action):
    queue = data["raid_queue"]
    i = next((i for i, item in enumerate(queue) if item["city"] == city), None)
    if i is None:
        return False
    if action == "remove":
        item = queue.pop(i)
        if item.get("workflow"):
            Workflow.objects.filter(pk=item["workflow"], game_account=job.game_account,
                                    root_job_id__isnull=True, status="waiting").update(
                status="cancelled", finished_at=timezone.now())
    else:
        index = {"up": i - 1, "down": i + 1, "next": 0}[action]
        if not 0 <= index < len(queue):
            return False
        queue.insert(index, queue.pop(i))
    return True


def queue_errors(rows, organization, *, insert_next=False):
    ids = {r["account"]["ga_id"] for r in rows}
    errors = [f'{r["target"]["name"]} — {", ".join(r["missing"])}' for r in rows if r["missing"]]
    chars = GameAccount.objects.filter(account__organization=organization, pk__in=ids).select_related("account__node")
    if len(chars) != len(ids):
        errors.append("Personagem indisponível.")
    for ga in chars:
        if (parse_version(ga.account.node.agent_version) or ()) < (0, 10, 0):
            errors.append(f"{ga.name} precisa do agente 0.10.0 para executar em fila.")
    offsets = {}
    for ga_id, raw in Job.objects.filter(game_account_id__in=ids, account__organization=organization,
            action_code=1008, status__in=ACTIVE).order_by("-created_at").values_list("game_account_id", "inputs_json"):
        data = _inputs(raw)
        if data.get("raid_position") and not data.get("_queue_successor"):
            offsets.setdefault(str(ga_id), data["raid_position"] + (0 if insert_next else len(data["raid_queue"])))
    for row in rows:
        row["position"] += offsets.get(row["account"]["ga_id"], 0)
    return errors


def queue_jobs(organization, server):
    return Job.objects.filter(account__organization=organization, game_account__server_id=server,
        action_code=1008, status__in=ACTIVE, inputs_json__contains='"raid_position"').select_related("game_account")


def queue_panel(jobs):
    heads = {}
    for job in jobs:
        data = _inputs(job.inputs_json)
        if data.get("raid_position") and not data.get("_queue_successor"):
            heads.setdefault(str(job.game_account_id), (job, data))
    if not heads:
        return []
    capacity = capacities(list(heads))
    panels = []
    for key, (job, data) in heads.items():
        pos = data["raid_position"]
        first = data.get("raid_target") or {"city": str(data["target_city_id"]), "name": str(data["target_city_id"])}
        rows = []
        for idx, item in enumerate([first, *data.get("raid_queue", [])]):
            done = int(data.get("_trips_done", 0)) if not idx else 0
            collected = int(data.get("_looted_total", 0)) if not idx else 0
            trip = (data.get("_travel_seconds") if not idx else None) or item.get("trip")
            rows.append({**item, "position": pos + idx, "done": done,
                "workflow": item.get("workflow") if idx else str(job.workflow_id),
                "estimate": estimate(item.get("total"), trip, capacity.get(key), done, collected)})
        panels.append({"job": job, "rows": rows, "paused": data.get("raid_paused"), "skip": data.get("raid_skip")})
    return panels


@transaction.atomic
def start_queues(rows, organization, *, insert_next=False):
    from apps.jobs.services.workflows import create_job_with_workflow
    from apps.telegram.api.webhook import _prepare_raid
    groups = {}
    for row in rows:
        groups.setdefault(row["account"]["ga_id"], []).append(target_item(row))
    locked = {str(g.pk): g for g in GameAccount.objects.select_for_update().filter(
        account__organization=organization, pk__in=groups).order_by("pk")}
    if len(locked) != len(groups):
        return [], ["Personagem indisponível."]
    heads = {}
    for job in Job.objects.select_for_update().filter(game_account_id__in=groups, action_code=1008,
                                                      status__in=ACTIVE).order_by("pk"):
        key = str(job.game_account_id)
        data = _inputs(job.inputs_json)
        taken = {str(data.get("target_city_id")), *(t["city"] for t in data.get("raid_queue", []))}
        if any(t["city"] in taken for t in groups[key]):
            return [], ["Alvo já incluído. Atualize a lista."]
        if data.get("_queue_successor"):
            return [], ["A fila está avançando. Atualize e tente novamente."]
        if data.get("raid_position"):
            if key in heads or (job.status == "running" and not data.get("raid_queue")):
                return [], ["A fila está trocando de etapa. Atualize e tente novamente."]
            heads[key] = job, data
    created = []
    for key, targets in groups.items():
        ga = locked[key]
        for item in targets:
            reserve_workflow(ga, item)
        if key in heads:
            job, data = heads[key]
            queue = data.get("raid_queue", [])
            data["raid_queue"] = targets + queue if insert_next else queue + targets
            job.inputs_json = json.dumps(data)
            job.save(update_fields=["inputs_json"])
        else:
            first = targets[0]
            ok, prepared = _prepare_raid(first["city"], first["island"], key, first["source"])
            if not ok:
                transaction.set_rollback(True)
                return [], [prepared]
            try:
                job = create_job_with_workflow(account=ga.account, game_account=ga, node=ga.account.node,
                    action_code=1008, inputs={**prepared[1], "raid_queue": targets[1:], "raid_position": 1,
                                              "raid_target": first},
                    explicit_workflow=Workflow.objects.get(pk=first["workflow"]), status="queued",
                    trigger_type="manual")
            except ValueError as exc:
                transaction.set_rollback(True)
                return [], [str(exc)]
        created.append(str(job.pk))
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
    return {**data, "raid_queue": queue[1:], "raid_position": current["raid_position"] + 1,
            "raid_target": item}


def next_workflow(job, order):
    item = order["raid_target"]
    if not item.get("workflow"):  # queue confirmed on 0.31
        return reserve_workflow(job.game_account, item)
    wf = Workflow.objects.select_for_update().filter(pk=item["workflow"], game_account_id=job.game_account_id,
        account_id=job.account_id, status="waiting", root_job_id__isnull=True, archived_at__isnull=True).first()
    if not wf or str(_inputs(wf.scope_json).get("city_id")) != item["city"]:
        raise ValueError("O próximo workflow não está disponível. Confira a fila.")
    return wf
