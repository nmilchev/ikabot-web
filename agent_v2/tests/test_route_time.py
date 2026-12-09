"""N-317: a shipment's time is known before sending it — the last time the game reported for the route, else the
map; a freighter takes 20x a merchant ship."""
import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location("route_time_under_test", Path(__file__).resolve().parents[1] / "services" / "route_time.py")
route_time = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(route_time)


def _city(city_id, island, x, y):
    return {"id": city_id, "island_id": island, "x": x, "y": y}


class RouteTimeTests(unittest.TestCase):
    def setUp(self):
        route_time.forget_all()

    def test_twenty_minutes_per_unit_of_distance_and_freighters_twenty_times_slower(self):
        yorel, reinhardt = _city("a", 1, 50, 50), _city("b", 2, 51, 50)
        self.assertEqual(route_time.travel_seconds(yorel, reinhardt), 1200)
        self.assertEqual(route_time.travel_seconds(yorel, reinhardt, freighters=True), 24_000)
        self.assertEqual(route_time.travel_seconds(_city("c", 3, 50, 50), _city("d", 4, 53, 54)), 6000)

    def test_same_island_takes_ten_minutes(self):
        self.assertEqual(route_time.travel_seconds(_city("a", 7, 50, 50), _city("b", 7, 50, 50)), 600)

    def test_the_time_the_game_reported_wins_over_the_map(self):
        origin, destination = _city("a", 1, 50, 50), _city("b", 2, 55, 50)
        route_time.remember_route("a", "b", travel_seconds=66_860, freighters=True)    # a miracle on the way
        self.assertEqual(route_time.travel_seconds(origin, destination), 3343)
        self.assertEqual(route_time.travel_seconds(origin, destination, freighters=True), 66_860)

    def test_unknown_route_is_unknown(self):
        self.assertIsNone(route_time.travel_seconds({"id": "a"}, {"id": "b"}))

    def test_loading_uses_the_rate_measured_at_the_port(self):
        origin, destination = _city("a", 1, 50, 50), _city("b", 2, 51, 50)
        self.assertEqual(route_time.shipment_seconds(origin, destination, 30_000), 1200 + 1000)
        route_time.remember_route("a", "b", travel_seconds=1200, freighters=False, loaded=30_000, loading_seconds=3000)
        self.assertEqual(route_time.shipment_seconds(origin, destination, 30_000), 1200 + 3000)


if __name__ == "__main__":
    unittest.main()
