import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def _load_military_runner_module():
    core_pkg = types.ModuleType("core")
    runner_registry = types.ModuleType("core.runner_registry")
    runner_registry.register_runner = lambda _code: (lambda cls: cls)
    core_pkg.runner_registry = runner_registry

    catalogs = types.ModuleType("core.catalogs")
    catalogs.TRAINING_UNITS = {
        "fleet": [{"id": 216, "name": "Aríete a Vapor"}],
        "troops": [{"id": 303, "name": "Hoplita"}],
    }
    core_pkg.catalogs = catalogs

    runners_pkg = types.ModuleType("runners")
    base_mod = types.ModuleType("runners.base")

    class BaseRunner:
        pass

    class RunnerResult:
        def __init__(self, *args, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    base_mod.BaseRunner = BaseRunner
    base_mod.RunnerResult = RunnerResult
    runners_pkg.base = base_mod

    services_pkg = types.ModuleType("services")
    resource_transport = types.ModuleType("services.resource_transport")
    resource_transport.account_ship_capacity = lambda *_args, **_kwargs: (500, 50000)   # N-347
    resource_transport.fetch_city_state = lambda *_args, **_kwargs: None   # N-347
    resource_transport.incoming_cargo_to_city = lambda *_args, **_kwargs: []   # N-347
    resource_transport.change_current_city = lambda *_args, **_kwargs: None
    services_pkg.resource_transport = resource_transport

    sessions_pkg = types.ModuleType("sessions")
    game_session_service = types.ModuleType("sessions.game_session_service")

    class LoginCooldownActive(Exception):
        pass

    game_session_service.LoginCooldownActive = LoginCooldownActive
    sessions_pkg.game_session_service = game_session_service

    sys.modules.update(
        {
            "core": core_pkg,
            "core.runner_registry": runner_registry,
            "core.catalogs": catalogs,
            "runners": runners_pkg,
            "runners.base": base_mod,
            "services": services_pkg,
            "services.resource_transport": resource_transport,
            "sessions": sessions_pkg,
            "sessions.game_session_service": game_session_service,
        }
    )

    spec = importlib.util.spec_from_file_location("military_runner_under_test", ROOT / "runners" / "military.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TrainUnitsRunnerMaintainTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_military_runner_module()
        self.original_sleep = self.module.time.sleep
        self.module.time.sleep = lambda *_args, **_kwargs: None

    def tearDown(self):
        self.module.time.sleep = self.original_sleep

    def _runner(self, snapshot, client, spawned, updates=None):
        runner = self.module.TrainUnitsRunner()
        runner.hub = SimpleNamespace(
            get_snapshot=lambda **_kwargs: snapshot,
            spawn_job=lambda *args, **kwargs: spawned.append({"args": args, "kwargs": kwargs}),
            update_snapshot=lambda *args, **kwargs: (updates.append((args, kwargs)) if updates is not None else None),
        )
        runner.resolve_credentials = lambda *_args, **_kwargs: {"ok": True}
        runner.get_or_login_game_client = lambda *_args, **_kwargs: client
        runner.save_game_client = lambda *_args, **_kwargs: None
        runner.log = lambda *_args, **_kwargs: None
        return runner

    def test_transfer_and_train_only_net_shortfall_same_cycle(self):
        snapshot = {"cities": [{"id": i, "name": str(i), "island_id": 11,
                    "buildings": [{"building":"barracks","position":8}]} for i in (1,2)]}
        orders, spawned = [], []
        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {303: 14 if city_id == 1 else 1}}
            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": [{"unit_id":303,"quantity":2+sum(orders)}] if city_id==2 else []}
            def train_units(self, city_id, position, units, building_type):
                orders.append(units[303])
        r = self._runner(snapshot, Client(), spawned)
        result = r._maintain_multi_city("job", "acc", "ga", {"city_ids":["1","2"], "target_garrison":{"303":10}},
                                        "troops", "selected_uniform", 120)
        self.assertTrue(result.success)
        self.assertEqual(spawned[0]["kwargs"]["inputs"]["units"], {"303":4})
        self.assertEqual(orders, [3])
        self.assertEqual(result.reschedule_seconds, 7200)

    def test_multi_city_spawns_1202_from_surplus_before_training(self):
        snapshot = {
            "cities": [
                {
                    "id": 39272,
                    "name": "Hell",
                    "island_id": 10,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {
                    "id": 39267,
                    "name": "Okolnir",
                    "island_id": 11,
                    "buildings": [{"building": "barracks", "position": 8}],
                },
            ],
            "military": {"by_city": []},
        }
        train_calls = []

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                self.last_building_type = building_type
                if city_id == 39272:
                    return {"counts": {216: 21}}
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": []}

            def train_units(self, *args, **kwargs):
                train_calls.append((args, kwargs))

        spawned = []
        runner = self._runner(snapshot, Client(), spawned)

        result = runner._maintain_multi_city(
            "job-1",
            "account-1",
            "ga-1",
            {
                "city_ids": ["39272", "39267"],
                "target_garrison": {"216": 2},
            },
            "fleet",
            "selected_uniform",
            120,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "redistribution_scheduled")
        self.assertEqual(len(spawned), 2)
        self.assertEqual(spawned[0]["kwargs"]["action_code"], 1202)
        self.assertEqual(
            spawned[0]["kwargs"]["inputs"],
            {"from_city_id": 39272, "to_city_id": 39267, "units": {"216": 2}, "from_maintain": True},
        )
        self.assertEqual(spawned[1]["kwargs"]["action_code"], 13)
        self.assertEqual(spawned[1]["kwargs"]["delay_seconds"], 45)
        self.assertEqual(spawned[1]["kwargs"]["inputs"]["retime_followup_action_code"], 1005)
        self.assertEqual(
            spawned[1]["kwargs"]["inputs"]["expected_movements"],
            [
                {
                    "from_city_id": 39272,
                    "to_city_id": 39267,
                    "from_city_name": "Hell",
                    "to_city_name": "Okolnir",
                    "units": {"216": 2},
                }
            ],
        )
        self.assertEqual(train_calls, [])

    def test_multi_city_updates_military_snapshot_from_live_garrison(self):
        snapshot = {
            "base_snapshot": {},
            "cities": [
                {
                    "id": 39272,
                    "name": "Hell",
                    "island_id": 10,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {
                    "id": 39267,
                    "name": "Okolnir",
                    "island_id": 11,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
            ],
            "military": {
                "by_city": [
                    {"city_id": 39272, "city_name": "Hell", "fleet": {"Aríete a Vapor": 21}, "troops": {}},
                    {"city_id": 39267, "city_name": "Okolnir", "fleet": {}, "troops": {}},
                ]
            },
        }

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                if city_id == 39272:
                    return {"counts": {216: 19}}
                if city_id == 39267:
                    return {"counts": {216: 2}}
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": []}

            def train_units(self, *args, **kwargs):
                raise AssertionError("should not train")

        updates = []
        runner = self._runner(snapshot, Client(), [], updates=updates)

        result = runner._maintain_multi_city(
            "job-1",
            "account-1",
            "ga-1",
            {
                "city_ids": ["39272", "39267"],
                "target_garrison": {"216": 2},
            },
            "fleet",
            "selected_uniform",
            120,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "at_target")
        self.assertEqual(len(updates), 1)
        payload = updates[0][0][1]
        by_city = payload["military"]["by_city"]
        hell = next(row for row in by_city if row["city_id"] == 39272)
        okolnir = next(row for row in by_city if row["city_id"] == 39267)
        self.assertEqual(hell["fleet"], {"Aríete a Vapor": 19})
        self.assertEqual(okolnir["fleet"], {"Aríete a Vapor": 2})

    def test_multi_city_trains_extra_for_cities_without_shipyard_when_no_surplus(self):
        snapshot = {
            "cities": [
                {
                    "id": 66482,
                    "name": "MM3",
                    "island_id": 10,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {
                    "id": 66486,
                    "name": "EE2",
                    "island_id": 11,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {"id": 66480, "name": "MM1", "island_id": 12, "buildings": []},
                {"id": 66481, "name": "MM2", "island_id": 13, "buildings": []},
            ],
            "military": {"by_city": []},
        }
        train_calls = []

        class Client:
            queues = {}

            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": list(self.queues.get(city_id, []))}

            def train_units(self, city_id, position, units, building_type):
                train_calls.append((city_id, units))
                self.queues.setdefault(city_id, []).extend({"unit_id": uid, "quantity": qty} for uid, qty in units.items())

        spawned = []
        runner = self._runner(snapshot, Client(), spawned)

        result = runner._maintain_multi_city(
            "job-1",
            "account-1",
            "ga-1",
            {
                "city_ids": ["66482", "66486", "66480", "66481"],
                "target_garrison": {"216": 2},
            },
            "fleet",
            "selected_uniform",
            120,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "trained")
        self.assertEqual(spawned, [])
        self.assertEqual(dict(train_calls), {66482: {216: 4}, 66486: {216: 4}})

    def test_multi_city_counts_training_queue_before_training_extra(self):
        snapshot = {
            "cities": [
                {
                    "id": 66482,
                    "name": "MM3",
                    "island_id": 10,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {
                    "id": 66486,
                    "name": "EE2",
                    "island_id": 11,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
                {"id": 66480, "name": "MM1", "island_id": 12, "buildings": []},
            ],
            "military": {"by_city": []},
        }
        train_calls = []

        class Client:
            queues = {}

            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": [{"unit_id": 216, "quantity": 2}] + list(self.queues.get(city_id, []))}

            def train_units(self, city_id, position, units, building_type):
                train_calls.append((city_id, units))
                self.queues.setdefault(city_id, []).extend({"unit_id": uid, "quantity": qty} for uid, qty in units.items())

        runner = self._runner(snapshot, Client(), [])

        result = runner._maintain_multi_city(
            "job-1",
            "account-1",
            "ga-1",
            {
                "city_ids": ["66482", "66486", "66480"],
                "target_garrison": {"216": 2},
            },
            "fleet",
            "selected_uniform",
            120,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "trained")
        self.assertEqual(train_calls, [(66482, {216: 2})])

    def test_multi_city_reschedules_to_training_queue_eta_when_queue_covers_deficit(self):
        snapshot = {
            "cities": [
                {
                    "id": 66482,
                    "name": "MM3",
                    "island_id": 10,
                    "buildings": [{"building": "shipyard", "position": 1}],
                },
            ],
            "military": {"by_city": []},
        }
        train_calls = []

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return {"training_queue": [{"unit_id": 216, "quantity": 2, "remaining_seconds": 600}]}

            def train_units(self, city_id, position, units, building_type):
                train_calls.append((city_id, units))

        runner = self._runner(snapshot, Client(), [])

        result = runner._maintain_multi_city(
            "job-1",
            "account-1",
            "ga-1",
            {
                "city_ids": ["66482"],
                "target_garrison": {"216": 2},
            },
            "fleet",
            "selected_uniform",
            120,
        )

        self.assertTrue(result.success)
        self.assertEqual(result.data["status"], "at_target")
        self.assertEqual(result.reschedule_seconds, 690)
        self.assertEqual(train_calls, [])


class TrainingCapacityTests(unittest.TestCase):
    """N-332: a city trains what it pays now, the rest goes to another city; a refused order is not 'trained'."""

    def setUp(self):
        self.module = _load_military_runner_module()
        self.original_sleep = self.module.time.sleep
        self.module.time.sleep = lambda *_args, **_kwargs: None

    def tearDown(self):
        self.module.time.sleep = self.original_sleep

    HOPLITE = {"unit_id": 303, "citizens": 1, "wood": 20, "sulfur": 14, "has_slider": True}

    def _state(self, citizens, queue=(), max_build=None):
        unit = dict(self.HOPLITE, max_build=max_build if max_build is not None else citizens)
        return {"units": [unit], "resources": {"citizens": citizens, "wood": 100000, "sulfur": 100000},
                "training_queue": list(queue)}

    def _runner(self, snapshot, client, logs):
        runner = self.module.TrainUnitsRunner()
        runner.hub = SimpleNamespace(get_snapshot=lambda **_kwargs: snapshot, spawn_job=lambda *a, **k: None,
                                     update_snapshot=lambda *a, **k: None, patch_snapshot_base=lambda *a, **k: None)
        runner.resolve_credentials = lambda *_args, **_kwargs: {"ok": True}
        runner.get_or_login_game_client = lambda *_args, **_kwargs: client
        runner.save_game_client = lambda *_args, **_kwargs: None
        runner.log = lambda _jid, level, message: logs.append((level, message))
        return runner

    def _snapshot(self, *cities):
        return {"cities": [{"id": cid, "name": name, "buildings": [{"building": "barracks", "position": 3}]}
                           for cid, name in cities], "military": {"by_city": []}}

    def test_fit_order_spends_citizens_and_returns_the_rest(self):
        capacity = self.module._training_capacity(self._state(10))
        fits, left = self.module._fit_order(capacity, {303: 50})
        self.assertEqual((fits, left), ({303: 10}, {303: 40}))
        self.assertEqual(self.module._shortage(capacity, left), "40 cidadãos")
        self.assertIsNone(self.module._training_capacity({"training_queue": []}))   # no reading: no cap
        self.assertEqual(self.module._fit_order(None, {303: 50}), ({303: 50}, {}))

    def test_short_city_trains_what_fits_and_the_rest_goes_to_a_city_with_room(self):
        citizens = {1: 200, 2: 10}   # Duma has room; Savana only 10 free citizens
        trained = []
        test = self

        class Client:
            queues = {}

            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {"303": 50} if city_id == 1 else {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return test._state(citizens[city_id], self.queues.get(city_id, []))

            def train_units(self, city_id, position, units, building_type):
                trained.append((city_id, dict(units)))
                self.queues.setdefault(city_id, []).extend({"unit_id": u, "quantity": q} for u, q in units.items())

        logs = []
        runner = self._runner(self._snapshot((1, "Duma"), (2, "Savana")), Client(), logs)
        result = runner._maintain_multi_city("job", "acc", "ga", {"city_ids": ["1", "2"], "target_garrison": {"303": 50}},
                                             "troops", "selected_uniform", 120)
        self.assertEqual(result.data["status"], "trained")
        self.assertEqual(sorted(trained), [(1, {303: 40}), (2, {303: 10})])
        self.assertTrue(any("Savana: cabe Hoplita x10 agora; para Hoplita x40 faltam 40 cidadãos" in m for _, m in logs), logs)
        self.assertTrue(any("Duma: treinando Hoplita x40 a mais para redistribuir depois" in m for _, m in logs), logs)

    def test_unit_costs_are_saved_even_when_the_page_says_occupied(self):
        test = self
        patches = []

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {"303": 50}}

            def fetch_barracks_state(self, city_id, position, building_type):
                state = test._state(10)
                state["occupied"] = True          # the page's notice misfires; the snapshot says free
                return state

        logs = []
        runner = self._runner(self._snapshot((2, "Savana")), Client(), logs)
        runner.hub.patch_snapshot_base = lambda ga, patch: patches.append(patch)
        runner._maintain_multi_city("job", "acc", "ga", {"city_ids": ["2"], "target_garrison": {"303": 50}},
                                    "troops", "selected_uniform", 120)
        self.assertEqual(patches[0]["unit_costs_troops"]["units"]["303"], {"citizens": 1, "wood": 20, "sulfur": 14})

    def test_no_room_anywhere_says_what_is_missing_and_trains_nothing(self):
        test = self
        trained = []

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                return test._state(0)

            def train_units(self, *args):
                trained.append(args)

        logs = []
        runner = self._runner(self._snapshot((2, "Savana")), Client(), logs)
        result = runner._maintain_multi_city("job", "acc", "ga", {"city_ids": ["2"], "target_garrison": {"303": 50}},
                                             "troops", "selected_uniform", 120)
        self.assertEqual(trained, [])
        self.assertEqual(result.data["status"], "waiting_resources")
        self.assertFalse(any("Sistema equilibrado" in m for _, m in logs), logs)
        self.assertTrue(any(level == "warn" and "Nenhuma cidade tem cidadaos/recursos livres para Hoplita x50" in m for level, m in logs), logs)

    def test_an_order_the_game_does_not_queue_is_not_counted_as_trained(self):
        test = self

        class Client:
            def fetch_stationed_units(self, city_id, building_type):
                return {"counts": {}}

            def fetch_barracks_state(self, city_id, position, building_type):
                state = test._state(100)
                state.pop("resources")       # no reading of the stock: no cap, the game decides
                return state

            def train_units(self, *args):
                return {"ok": True}          # the game answers without an error but queues nothing

        logs = []
        runner = self._runner(self._snapshot((2, "Savana")), Client(), logs)
        result = runner._maintain_multi_city("job", "acc", "ga", {"city_ids": ["2"], "target_garrison": {"303": 50}},
                                             "troops", "selected_uniform", 120)
        self.assertNotEqual(result.data["status"], "trained")
        self.assertEqual(result.data["errors"], ["2"])
        self.assertTrue(any("Savana: o jogo nao aceitou Hoplita x50" in m for _, m in logs), logs)


class StationUnitsRunnerSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_military_runner_module()

    def test_station_runner_decrements_source_military_snapshot(self):
        snapshot = {
            "base_snapshot": {},
            "cities": [{"id": 39272, "name": "Hell"}, {"id": 39267, "name": "Okolnir"}],
            "military": {
                "by_city": [
                    {"city_id": 39272, "fleet": {"Ariete a Vapor": 21}, "troops": {}},
                    {"city_id": 39267, "fleet": {}, "troops": {}},
                ]
            },
        }
        updates = []

        class Hub:
            def get_snapshot(self, **_kwargs):
                return snapshot

            def update_snapshot(self, *args, **kwargs):
                updates.append((args, kwargs))
                return {"ok": True}

        runner = self.module.StationUnitsRunner()
        runner.hub = Hub()
        runner.log = lambda *_args, **_kwargs: None

        runner._patch_snapshot_after_station(
            job_id="job-1",
            account_id="account-1",
            game_account_id="ga-1",
            from_city_id=39272,
            units={216: 2},
            scope="fleet",
            catalog={216: "Ariete a Vapor"},
        )

        self.assertEqual(len(updates), 1)
        payload = updates[0][0][1]
        by_city = payload["military"]["by_city"]
        hell = next(row for row in by_city if row["city_id"] == 39272)
        okolnir = next(row for row in by_city if row["city_id"] == 39267)
        self.assertEqual(hell["fleet"], {"Ariete a Vapor": 19})
        self.assertEqual(okolnir["fleet"], {})


class MilitaryMovementsRunnerRetimeTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_military_runner_module()
        self.original_time = self.module.time.time
        self.module.time.time = lambda: 1000

    def tearDown(self):
        self.module.time.time = self.original_time

    def test_military_movements_retimes_followup_from_movement_eta(self):
        calls = []

        class Hub:
            def get_snapshot(self, **_kwargs):
                return {"cities": [{"id": 1, "name": "Any"}]}

            def update_military_movements(self, *args, **kwargs):
                calls.append(("update", args, kwargs))

            def retime_root_followup_job(self, **kwargs):
                calls.append(("retime", kwargs))
                return {"updated": True}

        class Client:
            def fetch_military_advisor(self, city_id):
                return {
                    "has_active_battle": False,
                    "port_occupied": False,
                    "ships_moving": 3,
                    "movements": ["deployfleet"],
                    "movement_details": [
                        {
                            "mission": "deployfleet",
                            "event_date": "0:10:00",
                            "event_time": 1300,
                            "is_returning": False,
                            "origin": {"name": "Other"},
                            "target": {"name": "Elsewhere", "avatarName": "OtherPlayer"},
                            "fleet": {"steamboat": 99},
                        },
                        {
                            "mission": "deployfleet",
                            "event_date": "5:20:04",
                            "event_time": 1600,
                            "is_returning": False,
                            "origin": {"name": "Hell"},
                            "target": {"name": "Glitnir", "avatarName": "BlackShadow701"},
                            "fleet": {"steamboat": 2},
                        },
                        {
                            "mission": "deployfleet",
                            "event_date": "5:32:16",
                            "event_time": 2800,
                            "is_returning": False,
                            "origin": {"name": "Hell"},
                            "target": {"name": "Okolnir", "avatarName": "BlackShadow701"},
                            "fleet": {"steamboat": 2},
                        },
                    ],
                }

        runner = self.module.MilitaryMovementsRunner()
        runner.hub = Hub()
        runner.resolve_credentials = lambda *_args, **_kwargs: {"ok": True}
        runner.get_or_login_game_client = lambda *_args, **_kwargs: Client()
        runner.save_game_client = lambda *_args, **_kwargs: None
        runner.log = lambda *_args, **_kwargs: None

        result = runner.execute(
            {
                "job_id": "job-13",
                "account_id": "account-1",
                "game_account_id": "ga-1",
                "root_job_id": "root-1",
                "inputs": {
                    "retime_followup_action_code": 1005,
                    "expected_movements": [
                        {"from_city_name": "Hell", "to_city_name": "Glitnir"},
                        {"from_city_name": "Hell", "to_city_name": "Okolnir"},
                    ],
                },
            }
        )

        self.assertTrue(result.success)
        retime = next(item for item in calls if item[0] == "retime")
        self.assertEqual(retime[1]["root_job_id"], "root-1")
        self.assertEqual(retime[1]["action_code"], 1005)
        self.assertEqual(retime[1]["delay_seconds"], 1800 + 90)


if __name__ == "__main__":
    unittest.main()
