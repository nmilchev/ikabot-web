"""Preview a selection without creating jobs. Reserve from a single snapshot per origin."""
from apps.accounts.services.agent_versions import parse_version
from apps.combat.models import RaidPolicy
from apps.combat.raid import REPLENISH, SHORTAGE, troops
from apps.espionage.api.views import _troops_dict_to_ids
from apps.game.models import AccountSnapshot
from apps.telegram.api.webhook import _prepare_raid


class RaidReview:
    def __init__(self, accounts, *, sequential=False):
        self.sequential = sequential
        self.positions = {}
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
        if self.sequential:
            self.positions[ga] = self.positions.get(ga, 0) + 1
            row["position"] = self.positions[ga]
        self.rows.append(row)
        if p is None:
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
        for unit in troops():
            uid = int(unit["id"])
            if uid in required:
                row["units"].append({**unit, "qty": required[uid]})
                lack = required[uid] - stock.get(uid, 0)
                if lack > 0:
                    row["missing"].append(f'{unit["name"]} × {lack}')
        if row["missing"]:
            self.blocked = True
            return False
        if not self.sequential:
            for uid, qty in required.items():
                stock[uid] -= qty
        return True
