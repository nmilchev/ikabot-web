"""N-378: the merchant ships of a character split between the raids it has going.

Each raid (one per target, as a raid lives on as a chain of rescheduled jobs) gets an equal part of the fleet; 10% stay
out of the raids even with freighters, as small routes require merchants. The agent asks this for
each trip and the Movimentos tab shows it, so both read the same numbers.
"""
from __future__ import annotations

import json
import math

RAID_ACTION_CODE = 1008
REDISTRIBUTION_SHARE = 0.10
ACTIVE = ("queued", "running", "scheduled")


def _inputs(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def active_raids(game_account_ids) -> dict[str, list[dict]]:
    """{game account id: [{"target", "job_id", "ships_out"}]}, one entry per target being raided."""
    from apps.jobs.models import Job

    out: dict[str, dict[str, dict]] = {}
    rows = (Job._base_manager.filter(game_account_id__in=list(game_account_ids), action_code=RAID_ACTION_CODE,
                                     status__in=ACTIVE)
            .order_by("created_at").values_list("pk", "game_account_id", "inputs_json"))
    for pk, ga_id, raw in rows:
        inputs = _inputs(raw)
        target = str(inputs.get("target_city_id") or pk)
        phase = str(inputs.get("_phase") or "send")
        if phase == "send" and (inputs.get("raid_paused") or inputs.get("raid_skip")):
            continue
        out.setdefault(str(ga_id), {})[target] = {
            "target": target, "job_id": str(pk), "phase": phase,
            # the ships of a trip are away from the send until the loot is home
            "ships_out": int(inputs.get("_transporters_sent") or 0) if phase in ("check_battle", "wait_movements") else 0,
        }
    return {ga: list(by_target.values()) for ga, by_target in out.items()}


def ship_plan(base: dict, raids: list[dict], extra_target: str = "") -> dict:
    """The split for one character: total, reserve (for the loot's shipping), share (per raid), raids."""
    base = base or {}
    raids = list(raids or [])
    if extra_target and extra_target not in {r["target"] for r in raids}:
        raids.append({"target": extra_target, "job_id": "", "phase": "send", "ships_out": 0})
    total = int(base.get("max_transporters") or 0)
    has_freighter = int(base.get("free_freighters") or 0) > 0
    reserve = 0 if total < 20 or not raids else math.ceil(total * REDISTRIBUTION_SHARE)
    share = max(1, (total - reserve) // len(raids)) if raids and total else 0
    return {"total": total, "reserve": reserve, "share": share, "raids": raids, "freighter": has_freighter,
            "free": int(base.get("free_transporters") or 0)}


def target_names(server_id: str, targets) -> dict[str, str]:
    """{city id: "City (owner)"} from the newest world reading."""
    from apps.worldintel.models import WorldDumpCity

    names: dict[str, str] = {}
    ids = [t for t in targets if str(t).isdigit()]
    if not ids:
        return names
    for cid, name, owner in (WorldDumpCity._base_manager.filter(game_city_id__in=ids, dump__game_account__server_id=server_id)
                             .order_by("dump__captured_at").values_list("game_city_id", "name", "owner_name")):
        names[str(cid)] = f"{name} ({owner})" if owner else str(name)
    return names


def held_ships(game_account_id: str, exclude_job_id: str = "") -> dict:
    """The merchant ships in port that belong to a raid's part (its part less what it has at sea): no other job may
    load them. The asking raid's own part is left out of it. {"held": n, "share", "reserve", "raids"}."""
    from apps.game.models import AccountSnapshot
    from apps.jobs.models import Job

    ga_id = str(game_account_id or "")
    raids = active_raids([ga_id]).get(ga_id, []) if ga_id else []
    if not raids:
        return {"held": 0, "share": 0, "reserve": 0, "raids": 0}
    snap = AccountSnapshot._base_manager.filter(game_account_id=ga_id).only("base_snapshot").first()
    plan = ship_plan((snap.base_snapshot if snap else {}) or {}, raids)
    own_target = ""
    if exclude_job_id:
        job = Job._base_manager.filter(pk=exclude_job_id).only("inputs_json").first()
        own_target = str(_inputs(job.inputs_json).get("target_city_id") or "") if job else ""
    held = sum(max(0, plan["share"] - r["ships_out"]) for r in plan["raids"] if r["target"] != own_target)
    return {"held": held, "share": plan["share"], "reserve": plan["reserve"], "raids": len(plan["raids"])}
