"""N-329: the barracks/shipyard queue, read from real pages (Reidan, 10/12/2026, two orders each; session token removed)."""
import unittest
from pathlib import Path

from game_client.actions.military import _parse_training_queue
from runners.military import TrainUnitsRunner

FIXTURES = Path(__file__).parent / "fixtures"


def _read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


class TrainingQueueTests(unittest.TestCase):
    def test_every_unit_of_every_barracks_order(self):
        queue = _parse_training_queue(_read("barracks_queue_two_units.html"), "troops")
        self.assertEqual(
            [(e["order"], e["status"], e["unit_id"], e["quantity"]) for e in queue],
            [(1, "active", 303, 300), (1, "active", 302, 180), (2, "waiting", 303, 30), (2, "waiting", 308, 30)],
        )
        # each order ends at its own time, exact from its countdown
        self.assertEqual(queue[0]["remaining_seconds"], 1796958701 - 1796943820)
        self.assertEqual(queue[2]["remaining_seconds"], 1796964877 - 1796943820)

    def test_every_unit_of_every_shipyard_order(self):
        queue = _parse_training_queue(_read("shipyard_queue_two_units.html"), "fleet")
        self.assertEqual(
            [(e["order"], e["unit_id"], e["quantity"]) for e in queue],
            [(1, 211, 10), (1, 218, 15), (2, 219, 1), (2, 220, 1)],
        )
        self.assertEqual(queue[0]["remaining_seconds"], 1796952848 - 1796943822)
        self.assertEqual(queue[3]["remaining_seconds"], 1796954096 - 1796943822)

    def test_without_the_countdown_script_the_shown_time_is_used(self):
        html = _read("barracks_queue_two_units.html").replace("getCountdown", "noCountdown")
        queue = _parse_training_queue(html, "troops")
        self.assertEqual(queue[0]["remaining_seconds"], 4 * 3600 + 8 * 60)
        self.assertEqual(queue[-1]["remaining_seconds"], 5 * 3600 + 50 * 60)

    def test_the_units_offered_below_the_queue_are_not_queued(self):
        queue = _parse_training_queue(_read("barracks_queue_two_units.html"), "troops")
        self.assertEqual(sum(e["quantity"] for e in queue), 300 + 180 + 30 + 30)

    def test_no_queue(self):
        self.assertEqual(_parse_training_queue('<div id="mainview"><div class="army army_small normal s303"></div>'
                                               '<div class="unitcounttextlabel">5</div></div>', "troops"), [])


class _Hub:
    def __init__(self):
        self.patches = []

    def patch_snapshot_base(self, game_account_id, patch):
        self.patches.append((game_account_id, patch))


class SavedQueueTests(unittest.TestCase):
    """What the training job keeps in the snapshot for the panel."""

    def _runner(self):
        runner = TrainUnitsRunner.__new__(TrainUnitsRunner)
        runner.hub = _Hub()
        runner.log = lambda *a, **k: None
        return runner

    def test_the_read_queue_is_kept_with_each_order_end(self):
        runner = self._runner()
        queue = _parse_training_queue(_read("barracks_queue_two_units.html"), "troops")
        previous = {"base_snapshot": {"training_queue_troops": {"cities": {
            "7": [{"unit": "Morteiro", "quantity": 5, "ends_at": 1000 + 60}],      # a city not read now, still running
            "8": [{"unit": "Morteiro", "quantity": 5, "ends_at": 1000 - 1}],       # ended
            "98022": [{"unit": "Hoplita", "quantity": 9, "ends_at": 1000 + 60}],   # read again now: replaced
        }}}}
        runner._save_training_queue("j", "ga", previous, "troops", {98022: queue},
                                    {303: "Hoplita", 302: "Espadachim", 308: "Gigante a Vapor"}, now=1000)
        ga, patch = runner.hub.patches[0]
        cities = patch["training_queue_troops"]["cities"]
        self.assertEqual(sorted(cities), ["7", "98022"])
        self.assertEqual([(e["unit"], e["quantity"], e["order"]) for e in cities["98022"]],
                         [("Hoplita", 300, 1), ("Espadachim", 180, 1), ("Hoplita", 30, 2), ("Gigante a Vapor", 30, 2)])
        self.assertEqual(cities["98022"][0]["ends_at"], 1000 + 1796958701 - 1796943820)

    def test_the_fleet_has_its_own_key_and_an_empty_queue_clears_the_city(self):
        runner = self._runner()
        previous = {"base_snapshot": {"training_queue_fleet": {"cities": {"5": [{"unit": "x", "quantity": 1, "ends_at": 2000}]}}}}
        runner._save_training_queue("j", "ga", previous, "fleet", {5: []}, {}, now=1000)
        self.assertEqual(runner.hub.patches[0][1], {"training_queue_fleet": {"read_at": 1000, "cities": {}}})


if __name__ == "__main__":
    unittest.main()
