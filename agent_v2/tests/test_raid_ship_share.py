"""N-378: raids of one character split the merchant ships, and a trip waits while its loot would not fit at home."""
import unittest

from runners.plunder import RaidCityRunner, _loot_by_resource


class _Hub:
    def __init__(self, raids=1):
        self.raids = raids
        self.spawned = []

    def get_raid_share(self, job_id):
        if self.raids is None:
            raise RuntimeError("404")
        return {"raids": self.raids}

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
    def test_two_raids_take_half_less_the_redistribution_ships(self):
        r = _runner(_Hub(raids=2))
        self.assertEqual(r._ship_share("j", _snap(), 215, {}), 96)      # (215 - 22) // 2

    def test_three_raids_take_a_third(self):
        self.assertEqual(_runner(_Hub(raids=3))._ship_share("j", _snap(), 215, {}), 64)

    def test_a_freighter_frees_the_redistribution_ships(self):
        self.assertEqual(_runner(_Hub(raids=2))._ship_share("j", _snap(freighters=3), 215, {}), 107)

    def test_never_more_than_the_free_ones(self):
        self.assertEqual(_runner(_Hub(raids=2))._ship_share("j", _snap(), 40, {}), 40)

    def test_an_older_hub_keeps_the_free_ones(self):
        self.assertEqual(_runner(_Hub(raids=None))._ship_share("j", _snap(), 215, {}), 215)


class StorageGateTests(unittest.TestCase):
    def gate(self, hub, snap, inputs, ships=200):
        return _runner(hub)._storage_gate("j", "ga", _Client(), snap, "98022", "1", ships, inputs)

    def test_room_for_the_loot_goes_now(self):
        self.assertIsNone(self.gate(_Hub(), _snap(wood=10000), {"_last_loot": {"wood": 60000}}))

    def test_near_full_shares_out_once_and_waits(self):
        hub = _Hub()
        res = self.gate(hub, _snap(wood=150000), {"_last_loot": {"wood": 60000}})
        self.assertEqual(res.reschedule_inputs["_storage_waits"], 1)
        self.assertEqual(hub.spawned[0]["action_code"], 3)
        self.assertEqual(hub.spawned[0]["inputs"]["strategy"], "evenly")
        again = self.gate(hub, _snap(wood=150000), {"_last_loot": {"wood": 60000}, "_storage_waits": 1})
        self.assertEqual(again.reschedule_inputs["_storage_waits"], 2)
        self.assertEqual(len(hub.spawned), 1)

    def test_after_the_waits_the_trip_goes_anyway(self):
        self.assertIsNone(self.gate(_Hub(), _snap(wood=190000), {"_last_loot": {"wood": 60000}, "_storage_waits": 8}))

    def test_first_trip_uses_the_spied_stock(self):
        hub = _Hub()
        self.assertIsNotNone(self.gate(hub, _snap(wood=120000), {}))

    def test_loot_names_from_the_battle_report(self):
        self.assertEqual(_loot_by_resource({"wood": 10, "glass": 5, "Ouro": 3}), {"wood": 10, "crystal": 5})


if __name__ == "__main__":
    unittest.main()
