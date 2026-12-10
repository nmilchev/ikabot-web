"""N-321: an action that already exists for the character.

Two jobs are *the same* when they are for the same character, the same action and the same choices in the
form. Only the fields the action declares in the catalog count -- what a loop writes into its own inputs
while it runs (carry-over, last value seen...) is not a choice and is left out -- and a field left empty
counts as its default. Several cities in one form are compared job by job where the hub creates one job per
city, so asking again for "all cities" after a new one was founded finds the old ones the same and only the
new city new.

Two jobs are *alike* when they are for the same character and action, with other choices, and share a city
(or the action has no city at all): not a repeat, but worth knowing before creating.

Construction is left out: it has its own merge (N-180).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

ACTIVE_STATUSES = ("queued", "scheduled", "running")
EXCLUDED_ACTIONS = {1002, 1301}                 # construction plans merge on their own
CITY_KEYS = ("city_id", "city", "cities", "city_ids", "own_city_ids", "source_city_id", "buyer_city_id",
             "from_city", "from_city_id")


def _catalog(action_code: int) -> dict:
    from core.actions import ACTION_CATALOG

    return ACTION_CATALOG.get(int(action_code)) or {}


def _norm(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else float(value)
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return None
        try:
            number = float(text)
        except ValueError:
            return {"true": True, "false": False, "on": True, "off": False}.get(text.lower(), text)
        return int(number) if number.is_integer() else number
    if isinstance(value, (list, tuple, set)):
        items = [_norm(item) for item in value]
        return sorted((item for item in items if item is not None), key=lambda item: json.dumps(item, sort_keys=True, default=str))
    if isinstance(value, dict):
        return {str(key): _norm(item) for key, item in sorted(value.items())}
    return str(value)


def config_of(action_code: int, inputs: dict) -> dict:
    """The choices that make an action what it is (see the module docstring)."""
    inputs = inputs or {}
    fields = _catalog(action_code).get("inputs") or []
    config = {}
    for spec in fields:
        key = spec.get("key")
        if not key:
            continue
        value = inputs.get(key, spec.get("default"))
        config[key] = _norm(value)
    if "city_id" in inputs and "city_id" not in config:          # one job per city: the city is part of it
        config["city_id"] = _norm(inputs.get("city_id"))
        for spec in fields:
            if spec.get("multiple") and spec.get("key") in config and spec.get("key") not in inputs:
                config.pop(spec["key"], None)                    # the list was split, the job keeps its city
    return {key: value for key, value in config.items() if value is not None and value != [] and value != ""}


def cities_of(inputs: dict) -> set[str]:
    found = set()
    for key in CITY_KEYS:
        value = (inputs or {}).get(key)
        if value in (None, "", []):
            continue
        for item in (value if isinstance(value, (list, tuple, set)) else [value]):
            if str(item).strip():
                found.add(str(item).strip())
    return found


def _inputs(job) -> dict:
    try:
        data = json.loads(job.inputs_json or "{}")
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


@dataclass
class Planned:
    """One job about to be created, and what already exists like it."""
    game_account: object
    action_code: int
    inputs: dict
    same: list = field(default_factory=list)       # active jobs with the same choices
    alike: list = field(default_factory=list)      # active jobs of the same action, other choices, a city in common

    @property
    def cities(self) -> set[str]:
        return cities_of(self.inputs)


def active_jobs(game_account, action_code: int):
    from apps.jobs.models import Job

    return (Job.objects.filter(game_account=game_account, action_code=int(action_code), status__in=ACTIVE_STATUSES)
            .select_related("workflow").order_by("created_at"))


def check(game_account, action_code: int, inputs: dict, *, existing=None) -> Planned:
    planned = Planned(game_account=game_account, action_code=int(action_code), inputs=dict(inputs or {}))
    if planned.action_code in EXCLUDED_ACTIONS or game_account is None:
        return planned
    mine = config_of(action_code, inputs)
    my_cities = planned.cities
    for job in (existing if existing is not None else active_jobs(game_account, action_code)):
        theirs = _inputs(job)
        if config_of(action_code, theirs) == mine:
            planned.same.append(job)
        elif not my_cities or not cities_of(theirs) or my_cities & cities_of(theirs):
            planned.alike.append(job)
    return planned


def check_many(items) -> list[Planned]:
    """items: (game_account, action_code, inputs). Reads each character's active jobs once."""
    cache = {}
    result = []
    for game_account, action_code, inputs in items:
        key = (getattr(game_account, "pk", None), int(action_code))
        if key not in cache:
            cache[key] = list(active_jobs(game_account, action_code)) if game_account is not None else []
        result.append(check(game_account, action_code, inputs, existing=cache[key]))
    return result


def cancel(jobs, *, user=None) -> int:
    """Substituir: the old ones stop the way the job page's Cancel stops them (the whole chain)."""
    from django.utils import timezone

    from apps.audit.services import record
    from apps.audit.signals import label
    from apps.jobs.views.jobs import _cancel_active_construction_reservations_for_jobs, _chain_jobs_qs

    done = 0
    seen = set()
    for job in jobs:
        if job.pk in seen:
            continue
        seen.add(job.pk)
        now = timezone.now()
        chain = _chain_jobs_qs(job)
        done += chain.filter(status__in=ACTIVE_STATUSES).update(
            status="cancelled", finished_at=now, updated_at=now, lease_expires_at=None)
        _cancel_active_construction_reservations_for_jobs(chain)
        record("job.cancelled", target=job, target_label=label(job), details={"reason": "substituído (N-321)"})
    return done


def city_names(game_account) -> dict[str, str]:
    """city id -> name, from the character's last reading (for the notice)."""
    try:
        snapshot = game_account.snapshot
    except Exception:
        return {}
    raw = getattr(snapshot, "cities", None) or []
    if isinstance(raw, dict):
        raw = list(raw.values())
    names = {}
    for city in raw if isinstance(raw, list) else []:
        if isinstance(city, dict):
            cid = city.get("id") or city.get("city_id")
            if cid is not None:
                names[str(cid)] = city.get("name") or str(cid)
    return names
