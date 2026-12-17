"""N-349: Distribuir treino splits the total by what each city pays now, never orders what a city cannot pay, keeps
what is left waiting and completes it on the next checks, and never orders more than the total."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def _load_military():
    """runners/military.py on its own, with the light stubs test_military_runner uses (other tests replace the
    runners package in sys.modules, so a plain import breaks under discover)."""
    stubs = {}
    core_pkg = types.ModuleType("core")
    registry = types.ModuleType("core.runner_registry")
    registry.register_runner = lambda _code: (lambda cls: cls)
    core_pkg.runner_registry = registry
    base = types.ModuleType("runners.base")

    class BaseRunner:
        pass

    class RunnerResult:
        def __init__(self, *args, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    base.BaseRunner, base.RunnerResult = BaseRunner, RunnerResult
    runners_pkg = types.ModuleType("runners")
    runners_pkg.base = base
    transport = types.ModuleType("services.resource_transport")
    transport.account_ship_capacity = lambda *_args, **_kwargs: (500, 50000)   # N-347
    transport.fetch_city_state = lambda *_args, **_kwargs: None   # N-347
    transport.incoming_cargo_to_city = lambda *_args, **_kwargs: []   # N-347
    transport.change_current_city = lambda *a, **k: None
    services_pkg = types.ModuleType("services")
    services_pkg.resource_transport = transport
    session_service = types.ModuleType("sessions.game_session_service")
    session_service.LoginCooldownActive = type("LoginCooldownActive", (Exception,), {})
    sessions_pkg = types.ModuleType("sessions")
    sessions_pkg.game_session_service = session_service
    stubs.update({"core": core_pkg, "core.runner_registry": registry, "runners": runners_pkg, "runners.base": base,
                  "services": services_pkg, "services.resource_transport": transport, "sessions": sessions_pkg,
                  "sessions.game_session_service": session_service})
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location("military_distribute_under_test", ROOT / "runners" / "military.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return module


military = _load_military()
TrainUnitsRunner, _split_by_capacity = military.TrainUnitsRunner, military._split_by_capacity

ROCKET = 218          # Lança-Foguetes: 1 citizen + 100 sulfur + 50 wood each (test costs)


def _state(citizens, sulfur, queued=0, offers=True):
    return {
        "resources": {"citizens": citizens, "wood": 100000, "wine": 0, "marble": 0, "crystal": 0, "sulfur": sulfur},
        "units": [{"unit_id": ROCKET, "citizens": 1, "wood": 50, "sulfur": 100, "has_slider": True, "max_build": 9999}]
        if offers else [],
        "training_queue": [{"unit_id": ROCKET, "quantity": queued}] if queued else [],
    }


def _capacity(citizens, sulfur):
    return military._training_capacity(_state(citizens, sulfur))


class SplitTests(unittest.TestCase):
    def test_parts_follow_what_each_city_pays(self):
        plan, left = _split_by_capacity({str(ROCKET): 100}, {1: _capacity(300, 30000), 2: _capacity(100, 10000)})
        self.assertEqual(plan, {1: {ROCKET: 75}, 2: {ROCKET: 25}})
        self.assertEqual(left, {})

    def test_a_city_that_pays_nothing_gets_nothing_and_the_rest_waits(self):
        plan, left = _split_by_capacity({str(ROCKET): 1000}, {1: _capacity(40, 100000), 2: _capacity(0, 100000),
                                                               3: _capacity(500, 6000)})
        self.assertEqual(plan, {1: {ROCKET: 40}, 3: {ROCKET: 60}})          # citizens in 1, sulfur in 3
        self.assertEqual(left, {ROCKET: 900})

    def test_never_more_than_asked(self):
        plan, left = _split_by_capacity({str(ROCKET): 7}, {1: _capacity(500, 90000), 2: _capacity(500, 90000),
                                                            3: _capacity(500, 90000)})
        self.assertEqual(sum(units[ROCKET] for units in plan.values()), 7)
        self.assertEqual(left, {})

    def test_a_city_without_a_reading_takes_an_even_part_of_what_the_others_cannot_pay(self):
        plan, left = _split_by_capacity({str(ROCKET): 50}, {1: _capacity(20, 90000), 2: None})
        self.assertEqual(plan, {1: {ROCKET: 20}, 2: {ROCKET: 30}})
        self.assertEqual(left, {})


class _Client:
    def __init__(self, states, refuse=()):
        self.states = states                       # city -> [citizens, sulfur, queued]
        self.refuse = set(refuse)
        self.orders = []

    def fetch_barracks_state(self, city_id, position, building_type):
        citizens, sulfur, queued = self.states[city_id]
        return _state(citizens, sulfur, queued)

    def train_units(self, city_id, position, order, building_type):
        self.orders.append((city_id, dict(order)))
        if city_id in self.refuse:
            return {}
        qty = order[ROCKET]
        citizens, sulfur, queued = self.states[city_id]
        self.states[city_id] = [citizens - qty, sulfur - 100 * qty, queued + qty]
        return {}


class _Hub:
    def get_snapshot(self, game_account_id=None, account_id=None):
        return {"cities": [
            {"id": city, "name": name, "buildings": [{"building": "shipyard", "position": 5}]}
            for city, name in ((1, "Porto"), (2, "Ilha"), (3, "Cabo"))
        ] + [{"id": 4, "name": "Vila", "buildings": []}]}


def _runner(client):
    runner = TrainUnitsRunner.__new__(TrainUnitsRunner)
    runner.hub = _Hub()
    runner.logs = []
    runner.log = lambda jid, level, msg: runner.logs.append((level, msg))
    runner.resolve_credentials = lambda *a, **k: {"email": "x"}
    runner.get_or_login_game_client = lambda *a, **k: client
    runner.save_game_client = lambda *a, **k: None
    return runner


def _inputs(**extra):
    return {"mode": "distribute", "building_type": "fleet", "city_ids": ["1", "2", "3", "4"],
            "units": {str(ROCKET): 1000}, "recheck_minutes": 60, **extra}


@patch.object(military.time, "sleep", lambda *_: None)
class DistributeRunTests(unittest.TestCase):
    def test_orders_what_the_cities_pay_and_waits_for_the_rest(self):
        client = _Client({1: [300, 30000, 0], 2: [0, 50000, 0], 3: [100, 10000, 0]})
        result = _runner(client).execute({"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": _inputs()})
        self.assertEqual(client.orders, [(1, {ROCKET: 300}), (3, {ROCKET: 100})])   # Ilha has no free citizens
        self.assertEqual(result.reschedule_seconds, 3600)
        self.assertEqual(result.reschedule_inputs["distributed_done"], {str(ROCKET): 400})
        self.assertEqual(result.data["missing"], {str(ROCKET): 600})

    def test_the_next_check_completes_the_total_and_stops(self):
        client = _Client({1: [900, 90000, 0], 2: [900, 90000, 0], 3: [0, 0, 0]})
        inputs = _inputs(distributed_done={str(ROCKET): 400})
        result = _runner(client).execute({"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": inputs})
        self.assertEqual(sum(order[ROCKET] for _city, order in client.orders), 600)
        self.assertEqual(result.data["status"], "complete")
        self.assertFalse(getattr(result, "reschedule_seconds", None))

    def test_an_order_the_game_refused_is_not_counted(self):
        client = _Client({1: [500, 90000, 0], 2: [500, 90000, 0]}, refuse={2})
        result = _runner(client).execute({"job_id": "j", "account_id": "a", "game_account_id": "g",
                                          "inputs": _inputs(units={str(ROCKET): 100}, city_ids=["1", "2"])})
        self.assertEqual(result.reschedule_inputs["distributed_done"], {str(ROCKET): 50})
        self.assertEqual(result.data["missing"], {str(ROCKET): 50})

    def test_already_complete_does_nothing(self):
        client = _Client({1: [500, 90000, 0]})
        result = _runner(client).execute({"job_id": "j", "account_id": "a", "game_account_id": "g",
                                          "inputs": _inputs(distributed_done={str(ROCKET): 1000})})
        self.assertEqual(client.orders, [])
        self.assertEqual(result.data["status"], "complete")


if __name__ == "__main__":
    unittest.main()
