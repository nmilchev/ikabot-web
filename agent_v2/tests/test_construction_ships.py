"""N-312: construction shipments go by merchant ship while the free ones carry them; a slow freighter on its way
neither holds the next request nor makes the city wait for it; freighters have their own miracle rule."""
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tests.test_construction import CITY_MODULE, ConstructionPlanRunner
from tests.test_construction_window import _Hub, _city, _donor, _plan

_spec = importlib.util.spec_from_file_location("miracle_speed_under_test", Path(__file__).resolve().parents[1] / "runners" / "miracle_speed.py")
miracle_speed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(miracle_speed)


def _runner(free_transporters=204, free_freighters=2):
    runner = ConstructionPlanRunner.__new__(ConstructionPlanRunner)
    runner.hub = _Hub()
    runner.logs = []
    runner.log = lambda jid, level, msg: runner.logs.append(msg)
    runner._get_snapshot = lambda jid, ga: {"base_snapshot": {"free_transporters": free_transporters, "free_freighters": free_freighters}}
    return runner


def _ship(runner, cargo, **kwargs):
    runner._dispatch_transport_shipment(job_id="j1", donor=_donor(), target_city=_city(20), amounts=cargo, support_by_city={},
                                        game_account_id="ga", freighter_threshold=30_000, covered_levels=2, multi_donor=False, **kwargs)
    return [(inputs.get("use_freighters"), sum(inputs.get(k, 0) for k in ("wood", "wine", "marble", "crystal", "sulfur")))
            for code, inputs in runner.hub.spawned if code == 2]


class ShipChoiceTests(unittest.TestCase):
    def setUp(self):
        # the shared loader stubs split_shipment as "all by merchant"; here a stand-in of the freighter rule:
        # cargo at or above the threshold goes by freighter when there are free ones
        def split(cargo_by_resource, threshold, free_freighters):
            total = sum(cargo_by_resource.values())
            return [(cargo_by_resource, bool(free_freighters) and total >= threshold)]
        original = CITY_MODULE.split_shipment
        CITY_MODULE.split_shipment = split
        self.addCleanup(setattr, CITY_MODULE, "split_shipment", original)

    def test_merchant_ships_carry_it_when_there_are_enough(self):
        self.assertEqual(_ship(_runner(), {"wood": 100_000}), [(False, 100_000)])

    def test_freighters_take_only_what_the_merchant_ships_cannot(self):
        self.assertEqual(_ship(_runner(free_transporters=100), {"wood": 150_000}), [(False, 50_000), (True, 100_000)])

    def test_ships_used_earlier_in_the_cycle_are_not_counted_twice(self):
        runner = _runner(free_transporters=100)
        _ship(runner, {"wood": 40_000})
        self.assertEqual(_ship(runner, {"wood": 40_000})[-2:], [(False, 10_000), (True, 30_000)])

    def test_a_top_up_goes_by_merchant_ship_whatever_the_size(self):
        self.assertEqual(_ship(_runner(free_transporters=0), {"wood": 60_000}, merchants_only=True), [(False, 60_000)])


class SlowSupportTests(unittest.TestCase):
    def _entry(self, freighters, hours):
        when = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
        return {"use_freighters": freighters, "monitor_mode": "arrival_check", "scheduled_for": when}

    def test_only_a_freighter_hours_away_is_slow(self):
        self.assertTrue(CITY_MODULE._support_is_slow(self._entry(True, 8)))
        self.assertFalse(CITY_MODULE._support_is_slow(self._entry(True, 1)))
        self.assertFalse(CITY_MODULE._support_is_slow(self._entry(False, 8)))     # a queued merchant top-up never asks again
        self.assertTrue(CITY_MODULE._support_is_slow({"use_freighters": True}))     # a freighter not yet sent

    def test_the_level_that_could_start_gets_its_gap_by_merchant_ship(self):
        runner = _runner()
        runner._slow_support_by_city = {"1": {"wood": 100_000, "wine": 0, "marble": 0, "crystal": 0, "sulfur": 0}}
        runner._get_client = lambda job: (object(), "ga")
        original = CITY_MODULE.incoming_cargo_to_city
        CITY_MODULE.incoming_cargo_to_city = lambda client, city_id: [(8 * 3600, {"wood": 100_000})]   # the freighter
        self.addCleanup(setattr, CITY_MODULE, "incoming_cargo_to_city", original)
        result = runner._top_up_slow_support(
            job={"job_id": "j1", "game_account_id": "ga", "inputs": {}},
            pending={"city_name": "Reinhardt", "building_name": "Santuário", "next_level": 23},
            cities=[_city(22), _donor()], city=_city(22),
            raw_missing={"wood": 23_000, "wine": 0, "marble": 0, "glas": 0, "sulfur": 0},
            support_by_city={"1": {"wood": 101_626, "wine": 0, "marble": 0, "crystal": 0, "sulfur": 0}},
            reserved_by_city={})
        self.assertIsNotNone(result)
        shipments = [inputs for code, inputs in runner.hub.spawned if code == 2]
        self.assertEqual(len(shipments), 1)
        self.assertFalse(shipments[0]["use_freighters"])
        self.assertEqual(shipments[0]["wood"], 21_400)           # 23.000 − 1.626 on a fast ship, rounded to 100

    def test_nothing_slow_on_its_way_means_no_top_up(self):
        runner = _runner()
        runner._slow_support_by_city = {}
        self.assertIsNone(runner._top_up_slow_support(
            job={"job_id": "j1", "inputs": {}}, pending={"city_name": "R", "building_name": "S", "next_level": 1},
            cities=[], city=_city(22), raw_missing={"wood": 5_000}, support_by_city={}, reserved_by_city={}))


class ArrivalWorthWaitingTests(unittest.TestCase):
    """What is coming, and for what, is known: only an arrival that brings what is missing holds the request."""

    def setUp(self):
        self.runner = _runner()
        self.runner._slow_support_by_city = {}
        self.arrivals = []
        original = CITY_MODULE.incoming_cargo_to_city
        CITY_MODULE.incoming_cargo_to_city = lambda client, city_id: self.arrivals
        self.addCleanup(setattr, CITY_MODULE, "incoming_cargo_to_city", original)

    def _wait(self, need, support=None):
        return self.runner._arrival_worth_waiting(client=object(), city_id="1", need=need, support_by_city=support or {})

    def test_a_ship_with_other_resources_does_not_hold_it(self):
        self.arrivals = [(600, {"wine": 9_000, "glas": 21_100})]        # the Borneo case: no wood
        wait, why = self._wait({"wood": 17_915})
        self.assertIsNone(wait)
        self.assertIn("wood", why)

    def test_a_ship_bringing_what_is_missing_soon_is_waited_for(self):
        self.arrivals = [(600, {"wood": 20_000})]
        self.assertEqual(self._wait({"wood": 17_915})[0], 600)

    def test_a_freighter_hours_away_is_not_waited_for(self):
        self.arrivals = [(18 * 3600, {"wood": 100_000})]
        self.assertIsNone(self._wait({"wood": 17_915})[0])

    def test_the_plans_own_shipment_already_counted_does_not_hold_it_again(self):
        self.arrivals = [(600, {"wood": 5_000})]                        # the plan's own ship, already taken off
        support = {"1": {"wood": 5_000, "wine": 0, "marble": 0, "crystal": 0, "sulfur": 0}}
        self.assertIsNone(self._wait({"wood": 12_000}, support)[0])


class PrefetchWithSlowArrivalTests(unittest.TestCase):
    def test_a_freighter_hours_away_does_not_hold_the_request_ahead(self):
        runner = _runner()
        runner._slow_support_by_city = {}
        original = CITY_MODULE.incoming_cargo_to_city
        CITY_MODULE.incoming_cargo_to_city = lambda client, city_id: [(18 * 3600, {"wine": 9_000, "glas": 21_100})]
        self.addCleanup(setattr, CITY_MODULE, "incoming_cargo_to_city", original)
        sent = runner._prefetch_window_transport(job={"job_id": "j1", "game_account_id": "ga", "inputs": {}}, client=object(),
                                                 cities=[_city(20, upgrading=True, wood=30_000), _donor()], plan_steps=_plan(),
                                                 support_by_city={}, cost_overrides={})
        self.assertTrue(sent)


class FreighterMiracleRuleTests(unittest.TestCase):
    RULES = {"speed_on_shipments": True, "ship_share": 15, "min_ships": 25, "freighter_share": 50, "min_freighters": 1}

    def test_freighters_follow_their_own_rule(self):
        self.assertTrue(miracle_speed.ship_share_reached(self.RULES, 2, 2, freighters=True))
        self.assertFalse(miracle_speed.ship_share_reached(self.RULES, 2, 2))                  # as merchant ships: under 25
        self.assertFalse(miracle_speed.ship_share_reached({**self.RULES, "freighter_share": 60}, 1, 2, freighters=True))

    def test_rules_from_an_older_hub_still_let_freighters_ask(self):
        old = {"speed_on_shipments": True, "ship_share": 15, "min_ships": 25}
        self.assertTrue(miracle_speed.ship_share_reached(old, 2, 2, freighters=True))


if __name__ == "__main__":
    unittest.main()
