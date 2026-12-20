"""N-377: who is spying whom right now, from the last reading of each hideout (SafehouseReading).

One line per spied player: which of our characters is there (one should take every city of the player),
how many of the player's cities have spies, spies per state, and the times: stationed since, next arrival,
next return. Built for dozens of players.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_tz

from django.db.models import Count
from django.utils import timezone

STALE = timedelta(hours=6)     # a reading older than this is shown faded
MAX_AGE = timedelta(hours=24)  # and one older than this is left out (nothing reads that hideout any more)


def _when(raw):
    if isinstance(raw, (int, float)) and raw > 0:
        return datetime.fromtimestamp(int(raw), tz=dt_tz.utc)
    if isinstance(raw, str) and raw:
        from django.utils.dateparse import parse_datetime
        return parse_datetime(raw)
    return None


def _dump_cities(readings):
    """game_city_id -> (owner_id, owner_name, tag) from the newest complete dump of each organization/world,
    and owner_id -> number of cities in it."""
    from apps.worldintel.models import WorldDump, WorldDumpCity

    wanted: dict = {}
    wanted_names: dict = {}
    for r in readings:
        key = (r.game_account.account.organization_id, r.game_account.server_id)
        groups = [g for g in r.groups or [] if isinstance(g, dict)]
        wanted.setdefault(key, set()).update(str(g.get("target_city_id") or "") for g in groups)
        # spies on the way or coming back come with the player's name only (no city id)
        wanted_names.setdefault(key, set()).update(str(g.get("owner") or "").strip() for g in groups
                                                   if not g.get("target_city_id") and str(g.get("owner") or "").strip())
    city_owner, city_total, name_owner = {}, {}, {}
    for (org, server), ids in wanted.items():
        dump = (WorldDump._base_manager.filter(account__organization_id=org, game_account__server_id=server, status="complete")
                .order_by("-captured_at").only("pk").first())
        if not dump:
            continue
        rows = WorldDumpCity._base_manager.filter(dump=dump, game_city_id__in=[i for i in ids if i])
        owners = set()
        for c in rows.only("game_city_id", "owner_id", "owner_name", "ally_tag"):
            city_owner[c.game_city_id] = (c.owner_id, c.owner_name, c.ally_tag)
            owners.add(c.owner_id)
        names = wanted_names.get((org, server)) or set()
        if names:
            from functools import reduce
            from operator import or_
            from django.db.models import Q

            match = reduce(or_, (Q(owner_name__iexact=n) for n in names))
            for city_id, city, owner_id, owner_name, tag in (
                    WorldDumpCity._base_manager.filter(match, dump=dump).exclude(owner_id="")
                    .values_list("game_city_id", "name", "owner_id", "owner_name", "ally_tag")):
                name_owner[str(owner_name).strip().casefold()] = (owner_id, owner_name, tag)
                name_owner[(str(owner_name).strip().casefold(), str(city or "").strip().casefold())] = city_id
                owners.add(owner_id)
        for row in (WorldDumpCity._base_manager.filter(dump=dump, owner_id__in=owners)
                    .values("owner_id").annotate(n=Count("pk"))):
            city_total[row["owner_id"]] = row["n"]
    return city_owner, city_total, name_owner


def board(game_accounts, *, now=None) -> dict:
    from apps.espionage.models import SafehouseReading

    now = now or timezone.now()
    readings = list(SafehouseReading._base_manager.filter(game_account__in=game_accounts, read_at__gte=now - MAX_AGE)
                    .select_related("game_account__account"))
    city_owner, city_total, name_owner = _dump_cities(readings)
    players: dict = {}
    totals = {"waiting": 0, "travelling": 0, "returning": 0}
    for reading in readings:
        stale = now - reading.read_at > STALE
        for g in reading.groups or []:
            if not isinstance(g, dict) or int(g.get("count_in_use") or 0) <= 0:
                continue
            count = int(g["count_in_use"])
            cid = str(g.get("target_city_id") or "") or str(name_owner.get(
                (str(g.get("owner") or "").strip().casefold(), str(g.get("city_name") or "").strip().casefold())) or "")
            raw_name = str(g.get("owner") or "").strip()
            owner_id, owner_name, tag = (city_owner.get(cid) or name_owner.get(raw_name.casefold())
                                         or ("", raw_name or "?", ""))
            state = "returning" if g.get("is_returning") else "waiting" if g.get("is_waiting") else "travelling"
            p = players.setdefault(owner_id or owner_name.casefold(), {
                "owner": owner_name, "tag": tag, "total_cities": city_total.get(owner_id),
                "accounts": set(), "cities": set(), "waiting": 0, "travelling": 0, "returning": 0,
                "since": None, "arrives": None, "returns": None, "stale": True, "rows": []})
            p["accounts"].add(reading.game_account.name)
            p["cities"].add(cid or g.get("city_name"))
            p[state] += count
            totals[state] += count
            p["stale"] = p["stale"] and stale
            when = _when(g.get("since")) if state == "waiting" else _when(g.get("return_timestamp"))
            slot = {"waiting": "since", "travelling": "arrives", "returning": "returns"}[state]
            if when and (p[slot] is None or when < p[slot]):
                p[slot] = when
            p["rows"].append({"account": reading.game_account.name, "from": reading.city_name,
                              "to": str(g.get("city_name") or cid), "count": count, "state": state,
                              "when": when, "stale": stale})
    out = []
    for p in players.values():
        p["accounts"] = sorted(p["accounts"], key=str.casefold)
        p["spied"] = len(p["cities"])
        p["count"] = p["waiting"] + p["travelling"] + p["returning"]
        p["split"] = len(p["accounts"]) > 1          # more than one of our characters on the same player
        p["rows"].sort(key=lambda r: (r["to"].casefold(), r["state"]))
        out.append(p)
    out.sort(key=lambda p: (p["owner"].casefold()))
    return {"players": out, "totals": totals, "count": sum(totals.values())}
