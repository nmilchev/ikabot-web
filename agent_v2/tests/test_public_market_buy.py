"""N-350: the general market purchase job (812) buys in trips as the free merchant ships allow, follows each trip
until it arrives, sends it on to the city that needs it, and stops with the reason when the account is closed, the
gold is at its reserve or no offer of an unregistered player is within the price."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WOOD = 0


def _load():
    """runners/market.py and runners/market_public_buy.py with light stubs, every module put back afterwards (other
    tests import the real packages)."""
    registry = types.ModuleType("core.runner_registry")
    registry.register_runner = lambda _code: (lambda cls: cls)
    core_pkg = types.ModuleType("core")
    core_pkg.runner_registry = registry
    market_actions = types.ModuleType("game_client.actions.market")
    market_actions.BuyAction = market_actions.CreateOfferAction = object
    html_parser = types.ModuleType("game_client.parsers.html_parser")
    html_parser.GamePageParser = type("GamePageParser", (), {"extract_action_request": lambda self, html: ""})
    base = types.ModuleType("runners.base")

    class RunnerResult:
        def __init__(self, *args, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    base.BaseRunner = type("BaseRunner", (), {})
    base.RunnerResult = RunnerResult
    transport = types.ModuleType("services.resource_transport")
    for name in ("_parse_free_transporters", "_parse_ship_capacity", "_parse_transport_times",
                 "estimate_incoming_transport_wait_seconds", "fetch_city_state"):
        setattr(transport, name, lambda *a, **k: None)
    sessions = types.ModuleType("sessions.game_session_service")
    sessions.LoginCooldownActive = type("LoginCooldownActive", (Exception,), {})
    stubs = {"core": core_pkg, "core.runner_registry": registry,
             "game_client": types.ModuleType("game_client"), "game_client.actions": types.ModuleType("game_client.actions"),
             "game_client.actions.market": market_actions, "game_client.parsers": types.ModuleType("game_client.parsers"),
             "game_client.parsers.html_parser": html_parser, "runners": types.ModuleType("runners"),
             "runners.base": base, "services": types.ModuleType("services"),
             "services.resource_transport": transport, "sessions": types.ModuleType("sessions"),
             "sessions.game_session_service": sessions}
    saved = {name: sys.modules.get(name) for name in [*stubs, "runners.market"]}
    sys.modules.update(stubs)
    try:
        modules = {}
        for name, file in (("runners.market", "market.py"), ("public_buy_under_test", "market_public_buy.py")):
            spec = importlib.util.spec_from_file_location(name, ROOT / "runners" / file)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            modules[name] = module
    finally:
        sys.modules.pop("public_buy_under_test", None)
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    return modules["public_buy_under_test"]


MODULE = _load()


def _offer(city_id, price, amount, player="Fulano"):
    return {"city_id": city_id, "city_name": f"C{city_id}", "player_name": player, "unit_price": price,
            "amount": amount, "distance": 2, "offer_type": 444, "resource_idx": WOOD}


class _Game:
    def __init__(self, offers, *, gold=1_000_000, ships_room=10 ** 9, ship_capacity=500):
        self.offers = offers
        self.gold = gold
        self.ships_room = ships_room
        self.ship_capacity = ship_capacity
        self.bought = []
        self.sent = []

    def modules(self):
        game = self

        class MarketScanAction:
            def __init__(self, client):
                pass

            def search(self, city_id, bo_pos, resource_idx, *, offer_type=444, max_pages=5):
                return {"offers": list(game.offers), "max_range": 9}

        class BuyAction:
            def __init__(self, client):
                self.last_purchase = None

            def execute(self, *, seller_city_id, amount, max_unit_price=0, **_kwargs):
                offer = next(o for o in game.offers if o["city_id"] == seller_city_id)
                game.bought.append((seller_city_id, amount, offer["unit_price"]))
                game.gold -= amount * offer["unit_price"]
                game.ships_room -= amount
                self.last_purchase = {"amount": amount, "unit_price": offer["unit_price"], "ships": -(-amount // 500),
                                      "seller_player": offer["player_name"]}

        class Plan:
            total_dispatched = 0

        def prepare_transport(client, *, from_city_id, to_city_id, requested):
            plan = Plan()
            plan.total_dispatched = sum(requested.values())
            game.sent.append((from_city_id, to_city_id, dict(requested)))
            return plan

        market = types.ModuleType("game_client.actions.market")
        market.BuyAction = BuyAction
        scan = types.ModuleType("game_client.actions.market_scan")
        scan.MarketScanAction, scan.OFFER_TYPE_SELL = MarketScanAction, 444
        transport = types.ModuleType("services.resource_transport")
        transport.estimate_next_ship_availability = lambda client, use_freighters=None: {"wait_seconds": 900}
        transport.fetch_city_state = lambda client, city_id: types.SimpleNamespace(available_resources={"wood": 1000})
        transport.prepare_transport = prepare_transport
        transport.submit_transport = lambda client, plan: {"ok": True}
        return {"game_client.actions.market": market, "game_client.actions.market_scan": scan,
                "services.resource_transport": transport}


class _Hub:
    def __init__(self, **terms):
        self.terms = {"open": True, "internal_open": True, "max_price": 0, "min_gold": 0, **terms}
        self.registered = set()
        self.purchases, self.updates, self.finished, self.scans = [], [], [], []

    def get_public_market_terms(self, ga):
        return self.terms

    def allowed_public_offers(self, *, game_account_id, offers):
        return [o["city_id"] for o in offers if o["city_id"] not in self.registered]

    def save_public_market_scan(self, *, game_account_id, job_id, scans):
        self.scans.append(scans)

    def public_market_purchase(self, order_id, data):
        self.purchases.append(data)
        return {"purchase_id": f"p{len(self.purchases)}", "charged": True}

    def public_market_purchase_update(self, order_id, trip_id, data):
        self.updates.append((trip_id, data))

    def public_market_order_finish(self, order_id, *, status, reason=""):
        self.finished.append((status, reason))


def _runner(game, hub, arrival=None):
    runner = MODULE.PublicMarketBuyRunner.__new__(MODULE.PublicMarketBuyRunner)
    runner.hub = hub
    runner.logs = []
    runner.log = lambda jid, level, msg: runner.logs.append(msg)
    runner.resolve_credentials = lambda *a, **k: {"email": "x"}
    runner.get_or_login_game_client = lambda *a, **k: object()
    runner.save_game_client = lambda *a, **k: None
    runner._preview_purchase_eta = lambda client, **kw: {
        "free_transporters": max(0, game.ships_room) // game.ship_capacity, "ship_capacity": game.ship_capacity,
        "travel_seconds": 600, "total_seconds": 900, "queue_seconds": 0, "loading_seconds": 300}
    runner._check_purchase_arrival_status = lambda **kw: arrival or {"state": "pending", "mode": "outbound", "delay_seconds": 300}
    return runner


def _job(**inputs):
    base = {"public_order_id": "o1", "resource_idx": WOOD, "buyer_city_id": 10, "buyer_city_name": "Porto",
            "target_city_id": 10, "target_city_name": "Porto", "buyer_branchoffice_pos": 4, "amount_total": 5000,
            "amount_needed": 3000}
    return {"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": {**base, **inputs}}


def _run(game, hub, job, arrival=None):
    with patch.dict(sys.modules, game.modules()), patch.object(MODULE, "live_gold", lambda client: game.gold):
        return _runner(game, hub, arrival).execute(job)


class PickOfferTests(unittest.TestCase):
    def test_cheapest_allowed_within_the_price(self):
        offers = [_offer(1, 5, 100), _offer(2, 9, 100), _offer(3, 7, 100), _offer(4, 30, 100)]
        self.assertEqual(MODULE.pick_offer(offers, {2, 3, 4}, 0)["city_id"], 3)        # 1 is registered in the hub
        self.assertEqual(MODULE.pick_offer(offers, {4}, 20), None)                       # above the price


class PurchaseTripTests(unittest.TestCase):
    def test_buys_what_the_free_ships_carry_and_follows_the_trip(self):
        game, hub = _Game([_offer(50, 8, 9000), _offer(51, 6, 9000)], ships_room=2000), _Hub()
        hub.registered = {51}                                   # cheaper, but an account of the hub
        result = _run(game, hub, _job())
        self.assertEqual(game.bought, [(50, 2000, 8)])
        self.assertEqual(hub.purchases[0]["gold_before"] - hub.purchases[0]["gold_after"], 16000)
        self.assertEqual(result.reschedule_inputs["purchase_monitor_mode"], "await_arrival")
        self.assertEqual(result.reschedule_inputs["trip_amount"], 2000)
        self.assertEqual(hub.scans[0][0]["resources"], [WOOD])     # the general market page gets what was read

    def test_a_trip_that_arrives_is_sent_on_and_the_next_trip_is_bought(self):
        game, hub = _Game([_offer(50, 8, 9000)], ships_room=2000), _Hub()
        job = _job(target_city_id=11, target_city_name="Vila", purchase_monitor_mode="await_arrival",
                   trip_purchase_id="p1", trip_amount=2000, trip_seller_city_id=50)
        result = _run(game, hub, job, arrival={"state": "arrived", "mode": "trade_advisor", "evidence": "ok"})
        self.assertEqual(hub.updates, [("p1", {"status": "delivered", "forwarded": True})])
        self.assertEqual(game.sent, [(10, 11, {"wood": 2000})])
        self.assertEqual(game.bought, [(50, 2000, 8)])            # the next 2.000 of the 5.000
        self.assertEqual(result.reschedule_inputs["delivered"], 2000)

    def test_the_last_trip_ends_the_order(self):
        game, hub = _Game([_offer(50, 8, 9000)]), _Hub()
        job = _job(delivered=3000, purchase_monitor_mode="await_arrival", trip_purchase_id="p2", trip_amount=2000,
                   trip_seller_city_id=50)
        result = _run(game, hub, job, arrival={"state": "arrived", "mode": "trade_advisor", "evidence": "ok"})
        self.assertEqual(hub.finished[0][0], "done")
        self.assertEqual(game.bought, [])
        self.assertFalse(getattr(result, "reschedule_seconds", None))

    def test_a_trip_at_sea_waits(self):
        game, hub = _Game([_offer(50, 8, 9000)]), _Hub()
        result = _run(game, hub, _job(purchase_monitor_mode="await_arrival", trip_purchase_id="p1", trip_amount=1000))
        self.assertEqual((result.reschedule_seconds, game.bought), (300, []))

    def test_no_free_ships_waits_for_them(self):
        game, hub = _Game([_offer(50, 8, 9000)], ships_room=0), _Hub()
        result = _run(game, hub, _job())
        self.assertEqual((result.data["status"], game.bought, hub.finished), ("waiting_ships", [], []))

    def test_the_gold_reserve_limits_and_stops(self):
        game, hub = _Game([_offer(50, 10, 9000)], gold=120_000), _Hub(min_gold=100_000)
        _run(game, hub, _job())
        self.assertEqual(game.bought, [(50, 2000, 10)])
        game2, hub2 = _Game([_offer(50, 10, 9000)], gold=100_000), _Hub(min_gold=100_000)
        _run(game2, hub2, _job())
        self.assertEqual((game2.bought, hub2.finished[0][0]), ([], "stopped"))

    def test_closed_account_or_no_offer_stops_with_the_reason(self):
        game, hub = _Game([_offer(50, 8, 9000)]), _Hub(open=False)
        _run(game, hub, _job())
        self.assertEqual(hub.finished, [("cancelled", "conta fechada para o mercado geral")])
        game, hub = _Game([_offer(50, 30, 9000)]), _Hub(max_price=20)
        _run(game, hub, _job())
        self.assertEqual(hub.finished, [("stopped", "sem oferta de madeira ate 20 de ouro por unidade")])


if __name__ == "__main__":
    unittest.main()
