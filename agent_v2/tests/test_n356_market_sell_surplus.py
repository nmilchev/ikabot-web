"""N-356: the surplus sale sells to the best paying buy requests of cities outside the hub, only what the missing gold
asks for, never below the warehouse limit or the minimum price."""

import unittest
from types import SimpleNamespace
from unittest import mock

from runners.market_sell_surplus import MarketSellSurplusRunner, rank_requests, units_for


class RankAndAmountTests(unittest.TestCase):
    def test_best_price_first_only_allowed_cities_and_the_minimum(self):
        requests = [
            {"city_id": 1, "unit_price": 12, "amount": 5000, "distance": 3},
            {"city_id": 2, "unit_price": 15, "amount": 5000, "distance": 9},
            {"city_id": 3, "unit_price": 15, "amount": 5000, "distance": 2},
            {"city_id": 4, "unit_price": 30, "amount": 5000, "distance": 1},   # a city of the hub
            {"city_id": 5, "unit_price": 9, "amount": 5000, "distance": 1},
        ]
        ranked = rank_requests(requests, {1, 2, 3, 5}, 10)
        self.assertEqual([r["city_id"] for r in ranked], [3, 2, 1])

    def test_only_the_gold_missing(self):
        self.assertEqual(units_for(80000, 15000, 14, 100000), 5715)
        self.assertEqual(units_for(80000, 3000, 14, 100000), 3000)
        self.assertEqual(units_for(80000, 15000, 14, 2000), 2000)
        self.assertEqual(units_for(0, 15000, 14, 2000), 0)


class RunnerTests(unittest.TestCase):
    def _runner(self, state):
        runner = MarketSellSurplusRunner.__new__(MarketSellSurplusRunner)
        runner.hub = mock.Mock()
        runner.hub.surplus_sale_state.return_value = state
        runner.hub.allowed_public_offers.return_value = [7, 8]
        runner.log = mock.Mock()
        runner.resolve_credentials = mock.Mock(return_value={"x": 1})
        runner.get_or_login_game_client = mock.Mock(return_value=object())
        runner.save_game_client = mock.Mock()
        return runner

    def _job(self):
        return {"job_id": "j", "account_id": "a", "game_account_id": "g",
                "inputs": {"surplus_sale_id": "s", "city_id": 10, "branchoffice_pos": 4, "resource_idx": 4,
                           "city_name": "Porto", "keep_pct": 80, "amount_max": 15000, "gold_target": 80000}}

    def test_sells_until_the_gold_and_keeps_the_limit(self):
        runner = self._runner({"status": "open", "gold_target": 80000, "gold_received": 0, "amount_max": 15000,
                               "amount_sold": 0, "min_unit_price": 0})
        city = SimpleNamespace(available_resources={"sulfur": 90000}, free_space={"sulfur": 10000})
        listing = {"offers": [{"city_id": 7, "unit_price": 10, "amount": 4000, "distance": 1, "player_name": "A"},
                              {"city_id": 8, "unit_price": 14, "amount": 3000, "distance": 5, "player_name": "B"}]}
        sold = []

        def sell(**kw):
            sold.append((kw["buyer_city_id"], kw["amount"]))
            price = 14 if kw["buyer_city_id"] == 8 else 10
            return {"amount": kw["amount"], "unit_price": price, "ships": 1, "buyer_city": "X", "buyer_player": "P"}

        with mock.patch("services.resource_transport.fetch_city_state", return_value=city, create=True), \
                mock.patch("game_client.actions.market_scan.MarketScanAction", create=True) as scan, \
                mock.patch("game_client.actions.market_sell.SellToRequestAction", create=True) as action:
            scan.return_value.search.return_value = listing
            action.return_value.execute.side_effect = sell
            result = runner.execute(self._job())
        # limit 80% of 100.000 = 80.000: 10.000 may go; the best price first (3.000 × 14 = 42.000), then only the
        # 38.000 still missing at 10
        self.assertEqual(sold, [(8, 3000), (7, 3800)])
        self.assertTrue(result.success)
        runner.hub.surplus_sale_finish.assert_called_once()
        self.assertEqual(runner.hub.surplus_sale_finish.call_args.kwargs["status"], "done")

    def test_below_the_limit_nothing_is_sold(self):
        runner = self._runner({"status": "open", "gold_target": 80000, "gold_received": 0, "amount_max": 15000,
                               "amount_sold": 0, "min_unit_price": 0})
        city = SimpleNamespace(available_resources={"sulfur": 80050}, free_space={"sulfur": 19950})
        with mock.patch("services.resource_transport.fetch_city_state", return_value=city, create=True), \
                mock.patch("game_client.actions.market_sell.SellToRequestAction", create=True) as action:
            runner.execute(self._job())
        action.return_value.execute.assert_not_called()
        self.assertEqual(runner.hub.surplus_sale_finish.call_args.kwargs["status"], "stopped")

    def test_a_closed_sale_does_nothing(self):
        runner = self._runner({"status": "cancelled"})
        result = runner.execute(self._job())
        self.assertTrue(result.success)
        runner.get_or_login_game_client.assert_not_called()


if __name__ == "__main__":
    unittest.main()
