"""Preview a selection without creating jobs. Reserve from a single snapshot per origin."""
from apps.accounts.services.agent_versions import parse_version
from apps.combat.models import RaidPolicy
from apps.combat.raid import REPLENISH, SHORTAGE, troops
from apps.espionage.api.views import _troops_dict_to_ids
from apps.game.models import AccountSnapshot
from apps.telegram.api.webhook import _prepare_raid


class RaidReview:
    def __init__(self, accounts, *, sequential=False):
        from .raid_queue import capacities
        self.capacity = capacities(list(accounts))
        self.sequential = sequential
        self.positions = {}
        self.queued = set()
        if sequential:
            from apps.jobs.models import Job
            from apps.jobs.services.raid_ships import ACTIVE
            self.queued = {str(pk) for pk in Job.objects.filter(game_account_id__in=accounts, action_code=1008,
                status__in=ACTIVE, inputs_json__contains='"target_city_id"').values_list("game_account_id", flat=True)}
        self.profiles = {str(p.game_account_id): p for p in
                         RaidPolicy.objects.select_related("game_account__account__node").filter(game_account_id__in=accounts)}
        self.stock = {}
        self.rows = []
        self.blocked = False
        for ga, military in AccountSnapshot.objects.filter(game_account_id__in=self.profiles).values_list("game_account_id", "military"):
            cities = (military or {}).get("by_city") or []
            for key, row in (cities.items() if isinstance(cities, dict) else enumerate(cities)):
                city = str(row.get("city_id") or key)
                self.stock[str(ga), city] = _troops_dict_to_ids(row.get("troops") or {})

    def add(self, target, account, source):
        ga = account["ga_id"]
        p = self.profiles.get(ga)
        row = {"target": target, "account": account, "source": source, "missing": []}
        from .raid_queue import estimate
        trip = next((c["trip"] for c in account["cities"] if c["city_id"] == source), None)
        row["estimate"] = estimate(target["total"], trip, self.capacity.get(ga))
        if self.sequential:
            self.positions[ga] = self.positions.get(ga, 0) + 1
            row["position"] = self.positions[ga]
        self.rows.append(row)
        if p is None:
            if target.get("defense_changes"):
                row["garrison"] = {"defense_changes": target["defense_changes"]}
            return True
        row.update(replenish=REPLENISH[p.replenish][0], shortage=SHORTAGE[p.shortage][0])
        if (parse_version(p.game_account.account.node.agent_version) or ()) < (0, 7, 0):
            row["missing"].append("Atualize o agente para 0.7.0 ou superior.")
        ok, prepared = _prepare_raid(target["city_id"], target["island_id"], ga, source)
        required = {int(k): v for k, v in p.units.items()}
        if ok:
            data = prepared[1]
            for uid, qty in data.get("recommended_units", {}).items():
                required[int(uid)] = max(required.get(int(uid), 0), int(qty))
            row.update(garrison=data.get("garrison_report"), wall=data["wall_level"], wall_source=data["wall_source"])
        else:
            row["missing"].append(prepared)
        stock = self.stock.get((ga, source), {})
        row["units"] = []
        shortages = []
        for unit in troops():
            uid = int(unit["id"])
            if uid in required:
                row["units"].append({**unit, "qty": required[uid]})
                lack = required[uid] - stock.get(uid, 0)
                if lack > 0:
                    shortages.append(f'{unit["name"]} × {lack}')
        pending = self.sequential and (row["position"] > 1 or ga in self.queued)
        if shortages and not pending and p.shortage == "other" and (
                parse_version(p.game_account.account.node.agent_version) or ()) >= (0, 12, 1):
            for city in account["cities"]:
                alternative = self.stock.get((ga, city["city_id"]), {})
                if all(alternative.get(uid, 0) >= qty for uid, qty in required.items()):
                    row["alternative"] = city["city"]
                    stock = alternative
                    break
        if pending or row.get("alternative"):
            row["waiting_units"] = shortages
        else:
            row["missing"].extend(shortages)
        if row["missing"]:
            self.blocked = True
            return False
        if not self.sequential:
            for uid, qty in required.items():
                stock[uid] -= qty
        return True


def origin_choices(rows, unassigned):
    """Accounts each row may switch to (one row per account on a target), and the origin shared by the whole batch."""
    used = {}
    for row in rows:
        used.setdefault(row["target"]["city_id"], set()).add(row["account"]["ga_id"])
    for row in rows:
        row["taken"] = used[row["target"]["city_id"]]
        row["spare"] = next((a["ga_id"] for a in row["target"]["accounts"] if a["ga_id"] not in row["taken"]), "")
    first = next((item["target"] for item in [*rows, *unassigned]), None)
    if not first:
        return {}
    shared = {"accounts": sorted(first["accounts"], key=lambda a: a["account"].casefold())}
    accounts = {row["account"]["ga_id"] for row in rows}
    if len(accounts) == 1 and not unassigned:
        sources = {row["source"] for row in rows}
        shared.update(ga_id=accounts.pop(), source=sources.pop() if len(sources) == 1 else "",
                      cities=sorted(rows[0]["account"]["cities"], key=lambda c: c["city"].casefold()))
    return shared
