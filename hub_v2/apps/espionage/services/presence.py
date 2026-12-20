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
    for r in readings:
        key = (r.game_account.account.organization_id, r.game_account.server_id)
        wanted.setdefault(key, set()).update(str(g.get("target_city_id") or "") for g in r.groups or [] if isinstance(g, dict))
    city_owner, city_total = {}, {}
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
        for row in (WorldDumpCity._base_manager.filter(dump=dump, owner_id__in=owners)
                    .values("owner_id").annotate(n=Count("pk"))):
            city_total[row["owner_id"]] = row["n"]
    return city_owner, city_total


def board(game_accounts, *, now=None) -> dict:
    from apps.espionage.models import SafehouseReading

    now = now or timezone.now()
    readings = list(SafehouseReading._base_manager.filter(game_account__in=game_accounts)
                    .select_related("game_account__account"))
    city_owner, city_total = _dump_cities(readings)
    players: dict = {}
    totals = {"waiting": 0, "travelling": 0, "returning": 0}
    for reading in readings:
        stale = now - reading.read_at > STALE
        for g in reading.groups or []:
            if not isinstance(g, dict) or int(g.get("count_in_use") or 0) <= 0:
                continue
            count = int(g["count_in_use"])
            cid = str(g.get("target_city_id") or "")
            owner_id, owner_name, tag = city_owner.get(cid, ("", str(g.get("owner") or "").strip() or "?", ""))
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
