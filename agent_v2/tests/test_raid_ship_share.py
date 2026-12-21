"""N-378: raids of one character split the merchant ships, and a trip waits while its loot would not fit at home."""
import unittest

from runners.plunder import RaidCityRunner, _loot_by_resource


class _Hub:
    def __init__(self, raids=1, **extra):
        self.raids = raids
        self.extra = extra
        self.spawned = []

    def get_raid_share(self, job_id):
        if self.raids is None:
            raise RuntimeError("404")
        if self.raids == "old":
            return {"raids": 2}                      # an older hub: the agent works the split out itself
        return dict({"raids": self.raids}, **self.extra)

    def spawn_job(self, parent, **kw):
        self.spawned.append(kw)
        return {}

    def get_latest_spy_intel(self, **kw):
        return {"resources": {"wood": 300000, "wine": 0, "marble": 100000}}


def _runner(hub):
    r = RaidCityRunner.__new__(RaidCityRunner)
    r.hub = hub
    r.logs = []
    r.log = lambda jid, level, msg: r.logs.append(msg)
    return r


def _snap(max_ships=215, freighters=0, wood=10000, wood_cap=200000):
    return {"base_snapshot": {"max_transporters": max_ships, "free_transporters": max_ships, "free_freighters": freighters},
            "cities": [{"id": 98022, "current_resources": {"resource": wood, "1": 0, "2": 0, "3": 0, "4": 0},
                        "max_resources": {"resource": wood_cap, "1": wood_cap, "2": wood_cap, "3": wood_cap, "4": wood_cap}},
                       {"id": 98023}]}


class _Client:
    _server_url = ""
    _action_request = ""

    def _request(self, *a, **kw):
        raise RuntimeError("offline")       # the last reading is used


class ShipShareTests(unittest.TestCase):
    def test_takes_its_part(self):
        r = _runner(_Hub(raids=2, share=96, reserve=22, total=215))
        self.assertEqual(r._ship_share("j", _snap(), 215, {}), 96)

    def test_leaves_the_other_raids_part_in_port(self):
        r = _runner(_Hub(raids=2, share=96, reserve=22, total=215, held_by_others=96))
        self.assertEqual(r._ship_share("j", _snap(), 150, {}), 32)  # 150 - 96 - 22 reserved

    def test_an_older_hub_split_here(self):
        self.assertEqual(_runner(_Hub(raids="old"))._ship_share("j", _snap(), 215, {}), 96)   # (215 - 22) // 2

    def test_a_failed_call_keeps_the_reserve(self):
        self.assertEqual(_runner(_Hub(raids=None))._ship_share("j", _snap(), 215, {}), 193)

    def test_freighters_do_not_cover_small_routes(self):
        r = _runner(_Hub(share=210, reserve=0, total=210))
        self.assertEqual(r._ship_share("j", _snap(210, 6), 210, {}), 189)

    def test_never_more_than_the_free_ones(self):
        self.assertEqual(_runner(_Hub(raids=2, share=96, total=215))._ship_share("j", _snap(), 40, {}), 18)


class TransshipTests(unittest.TestCase):
    def snap(self, freighters=0):
        snap = _snap(freighters=freighters)
        snap["cities"] = [
            {"id": 98022, "name": "Reidan"},
            {"id": 1, "name": "A", "current_resources": {"resource": 0, "1": 0, "2": 0, "3": 0, "4": 0},
             "max_resources": {"resource": 100000, "1": 100000, "2": 100000, "3": 100000, "4": 100000}},
            {"id": 2, "name": "B", "current_resources": {"resource": 60000, "1": 0, "2": 0, "3": 0, "4": 0},
             "max_resources": {"resource": 100000, "1": 100000, "2": 100000, "3": 100000, "4": 100000}}]
        return snap

    def test_the_loot_goes_on_by_room_with_the_kept_ships(self):
        hub = _Hub(raids=2, share=96, reserve=22, total=215)
        sent = _runner(hub)._transship("j", "ga", self.snap(), "98022", {"_last_loot": {"wood": 30000, "marble": 4000}})
        routes = {s["inputs"]["to_city"]: s["inputs"] for s in hub.spawned}
        self.assertEqual(routes["1"]["wood"], 22500)            # room 90 000 of 120 000
        self.assertEqual(routes["2"]["wood"], 7500)             # room 30 000
        self.assertEqual(routes["1"]["max_ships"], 11)          # the 22 kept ships, between the two routes
        self.assertFalse(routes["1"]["use_freighters"])
        self.assertEqual(sent["wood"], 30000)

    def test_big_loads_by_freighter(self):
        hub = _Hub(raids=2, share=107, reserve=0, total=215)
        _runner(hub)._transship("j", "ga", self.snap(freighters=2), "98022", {"_last_loot": {"wood": 80000}})
        big = [s["inputs"] for s in hub.spawned if s["inputs"]["to_city"] == "1"][0]
        self.assertTrue(big["use_freighters"])
        self.assertEqual(big["max_ships"], 0)

    def test_nothing_brought_nothing_sent(self):
        hub = _Hub()
        self.assertEqual(_runner(hub)._transship("j", "ga", self.snap(), "98022", {}), {})
        self.assertEqual(hub.spawned, [])


class StorageGateTests(unittest.TestCase):
    def gate(self, hub, snap, inputs, ships=200):
        return _runner(hub)._storage_gate("j", "ga", _Client(), snap, "98022", "1", ships, inputs)

    def test_room_for_the_loot_goes_now(self):
        self.assertIsNone(self.gate(_Hub(), _snap(wood=10000), {"_last_loot": {"wood": 60000}}))

    def test_near_full_waits_without_a_distribution(self):
        hub = _Hub()
        res = self.gate(hub, _snap(wood=150000), {"_last_loot": {"wood": 60000}})
        self.assertEqual(res.reschedule_inputs["_storage_waits"], 1)
        self.assertEqual(hub.spawned, [])

    def test_what_is_being_shipped_on_counts_as_gone(self):
        r = _runner(_Hub())
        self.assertIsNone(r._storage_gate("j", "ga", _Client(), _snap(wood=150000), "98022", "1", 200,
                                          {"_last_loot": {"wood": 60000}}, outgoing={"wood": 60000}))

    def test_after_the_waits_the_trip_goes_anyway(self):
        self.assertIsNone(self.gate(_Hub(), _snap(wood=190000), {"_last_loot": {"wood": 60000}, "_storage_waits": 8}))

    def test_first_trip_uses_the_spied_stock(self):
        hub = _Hub()
        self.assertIsNotNone(self.gate(hub, _snap(wood=120000), {}))

    def test_loot_names_from_the_battle_report(self):
        self.assertEqual(_loot_by_resource({"wood": 10, "glass": 5, "Ouro": 3}), {"wood": 10, "crystal": 5})


if __name__ == "__main__":
    unittest.main()


class NoShipsTests(unittest.TestCase):
    def test_waits_for_the_first_ships_back_without_an_error(self):
        import time
        hub = _Hub()
        now = int(time.time())
        hub.get_military_movements = lambda ga: {"movements": {"movement_details": [
            {"is_own": True, "is_returning": True, "event_time": now + 3600},
            {"is_own": True, "is_returning": True, "event_time": now + 7200},
            {"is_own": False, "is_returning": True, "event_time": now + 600}]}}
        res = _runner(hub)._wait_for_ships("j", "ga", {"target_city_id": "23966"}, "98025")
        self.assertTrue(res.success)
        self.assertTrue(3600 <= res.reschedule_seconds <= 3600 + 5 * 60 + 1)
        self.assertEqual(res.reschedule_inputs["_source_city_id"], "98025")

    def test_without_a_reading_looks_again_in_half_an_hour(self):
        hub = _Hub()
        hub.get_military_movements = lambda ga: {}
        self.assertEqual(_runner(hub)._wait_for_ships("j", "ga", {}, "1").reschedule_seconds, 30 * 60)
