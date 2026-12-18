"""N-350: a construction plan of an account open to the general market asks the hub for an order per missing
resource -- what the level lacks, up to what the next two levels lack, at least 5.000, never more than the warehouse
holds -- and waits for it; a closed account asks for nothing."""
import unittest

from tests.test_construction import CITY_MODULE, ConstructionPlanRunner


class _Hub:
    def __init__(self, answer=None, **terms):
        self.terms = {"open": True, "internal_open": True, "max_price": 0, "min_gold": 0, **terms}
        self.answer = answer or {"ok": True, "created": True, "order_id": "o1", "status": "open"}
        self.orders = []

    def get_public_market_terms(self, game_account_id):
        return self.terms

    def create_public_market_order(self, **kwargs):
        self.orders.append(kwargs)
        return self.answer


def _runner(hub):
    runner = ConstructionPlanRunner.__new__(ConstructionPlanRunner)
    runner.hub = hub
    runner.logs = []
    runner.log = lambda jid, level, msg: runner.logs.append(msg)
    runner._public_market = None
    return runner


CITY = {"id": "10", "name": "Polis", "warehouse_capacity": 60000, "wood": 20000, "marble": 1000}
PENDING = {"city_name": "Polis", "building_name": "Armazem", "next_level": 5, "level_rows": [
    {"level": 5, "costs": {"wood": 30000, "marble": 4000}},
    {"level": 6, "costs": {"wood": 36000, "marble": 5000}},
]}
JOB = {"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": {}}


def _cover(hub, missing, city=CITY):
    runner = _runner(hub)
    result = runner._try_cover_with_public_market(job=JOB, cities=[city], target_city=city, pending=PENDING,
                                                  missing=missing)
    return runner, result


class PublicMarketOrderRequestTests(unittest.TestCase):
    def test_two_levels_when_the_warehouse_holds_them(self):
        hub = _Hub()
        _runner_, (wait, _extra) = _cover(hub, {"wood": 10000, "marble": 3000})
        self.assertEqual([(o["resource_idx"], o["amount_needed"], o["amount_target"]) for o in hub.orders], [
            (0, 10000, 60000 - 20000),          # two levels would be 46.000: the warehouse holds 40.000 more
            (2, 3000, 3000 + 5000),
        ])
        self.assertEqual(wait, CITY_MODULE.TRANSPORT_RECHECK_SECONDS)
        self.assertEqual(hub.orders[0]["purpose"], "Armazem Lv 5")       # N-354: what asked for it

    def test_at_least_five_thousand(self):
        hub = _Hub()
        pending = {**PENDING, "level_rows": PENDING["level_rows"][:1]}
        runner = _runner(hub)
        runner._try_cover_with_public_market(job=JOB, cities=[CITY], target_city=CITY, pending=pending,
                                             missing={"marble": 700})
        self.assertEqual(hub.orders[0]["amount_target"], 5000)

    def test_closed_account_asks_nothing(self):
        hub = _Hub(open=False)
        self.assertEqual(_cover(hub, {"wood": 10000})[1], (None, None))
        self.assertEqual(hub.orders, [])

    def test_a_refused_order_does_not_hold_the_plan(self):
        hub = _Hub(answer={"ok": False, "error": "cooldown", "detail": "sem oferta"})
        runner, result = _cover(hub, {"wood": 10000})
        self.assertEqual(result, (None, None))
        self.assertIn("compra parada ha pouco (sem oferta)", runner.logs[-1])

    def test_an_old_hub_without_the_terms_changes_nothing(self):
        class OldHub:
            def get_public_market_terms(self, game_account_id):
                raise RuntimeError("404")

        runner = _runner(OldHub())
        self.assertEqual(runner._try_cover_with_public_market(job=JOB, cities=[CITY], target_city=CITY,
                                                              pending=PENDING, missing={"wood": 1}), (None, None))
        self.assertEqual(runner._public_market_state(JOB)["terms"], {})


if __name__ == "__main__":
    unittest.main()
