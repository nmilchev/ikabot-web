"""N-309: a construction plan holds, in each city, the next two levels it will build — also while the
building is being upgraded, and across steps when one ends."""
import unittest

from tests.test_construction import ConstructionPlanRunner


def _rows(first, last, wood=1000):
    return [{"level": level, "costs": {"wood": wood * level, "wine": 0, "marble": 10 * level, "glas": 0, "sulfur": 0}}
            for level in range(first, last + 1)]


def _city(shrine_level, upgrading=False, wood=67_924, marble=67_657):
    return {"id": "1", "name": "Reinhardt", "wood": wood, "wine": 0, "marble": marble, "crystal": 0, "sulfur": 0,
            "buildings": [
                {"building": "shrineOfOlympus", "level": shrine_level, "position": 5, "is_upgrading": upgrading},
                {"building": "warehouse", "level": 10, "position": 6},
            ]}


def _plan(shrine_target=30):
    return [
        {"index": 1, "city_id": "1", "building_id": "shrineOfOlympus", "building_name": "Santuário",
         "building_position": 5, "mode": "upgrade", "target_level": shrine_target, "level_rows": _rows(1, 30)},
        {"index": 2, "city_id": "1", "building_id": "warehouse", "building_name": "Armazém",
         "building_position": 6, "mode": "upgrade", "target_level": 12, "level_rows": _rows(1, 12, wood=100)},
    ]


class ReservationWindowTests(unittest.TestCase):
    def setUp(self):
        self.runner = ConstructionPlanRunner.__new__(ConstructionPlanRunner)

    def _levels(self, city, plan):
        window = self.runner._construction_window_levels(cities=[city], city=city, city_id="1", plan_steps=plan, cost_overrides={})
        return [(step["building_id"], level) for step, level, _costs in window]

    def test_a_building_being_upgraded_keeps_the_two_levels_after_the_one_in_progress(self):
        self.assertEqual(self._levels(_city(20, upgrading=True), _plan()), [("shrineOfOlympus", 22), ("shrineOfOlympus", 23)])
        reserved = self.runner._build_live_construction_reservations(cities=[_city(20, upgrading=True, wood=30_000)], plan_steps=_plan())
        self.assertEqual(reserved["1"]["wood"], {"reserved_local": 30_000, "shortfall": 22_000 + 23_000 - 30_000})
        self.assertEqual(reserved["1"]["marble"], {"reserved_local": 450, "shortfall": 0})

    def test_an_idle_building_holds_its_next_two_levels(self):
        self.assertEqual(self._levels(_city(20), _plan()), [("shrineOfOlympus", 21), ("shrineOfOlympus", 22)])

    def test_the_window_runs_into_the_next_step_when_one_ends(self):
        self.assertEqual(self._levels(_city(29), _plan()), [("shrineOfOlympus", 30), ("warehouse", 11)])
        self.assertEqual(self._levels(_city(29, upgrading=True), _plan()), [("warehouse", 11), ("warehouse", 12)])

    def test_a_city_with_nothing_left_holds_nothing(self):
        city = _city(30)
        city["buildings"][1]["level"] = 12
        self.assertEqual(self.runner._build_live_construction_reservations(cities=[city], plan_steps=_plan()), {})

    def test_stock_is_counted_once_and_what_is_on_its_way_lowers_the_shortfall(self):
        reserved = self.runner._build_live_construction_reservations(
            cities=[_city(20, wood=10_000)], plan_steps=_plan(),
            support_by_city={"1": {"wood": 20_000, "wine": 0, "marble": 0, "crystal": 0, "sulfur": 0}})
        self.assertEqual(reserved["1"]["wood"], {"reserved_local": 10_000, "shortfall": 21_000 + 22_000 - 10_000 - 20_000})


if __name__ == "__main__":
    unittest.main()
