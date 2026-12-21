"""N-343: the raid's log says what the hub knew of the garrison (spied when, wall from where, the report's link),
and the panel's free ships drop by the ships actually sent."""
import unittest
from unittest import mock

from runners.plunder import RaidCityRunner, garrison_link, garrison_text


class GarrisonTextTests(unittest.TestCase):
    def test_spied_empty_with_date_wall_and_link(self):
        inputs = {"wall_level": 21, "wall_source": "estimada pela cidade nível 27",
                  "garrison_report": {"date": "07/11/2026", "empty": True, "url": "/espionage/?target_city=10677&mission_id=6"}}
        self.assertEqual(garrison_text(inputs), "Guarnição vazia, espionada em 07/11/2026, muralha 21 (estimada pela cidade nível 27)")
        self.assertEqual(garrison_link(inputs), " - /espionage/?target_city=10677&mission_id=6")

    def test_never_spied_is_unknown(self):
        self.assertEqual(garrison_text({}), "Guarnição do alvo desconhecida (sem espionagem)")
        self.assertEqual(garrison_link({}), "")

    def test_spied_with_troops(self):
        self.assertTrue(garrison_text({"garrison_report": {"date": "01/12/2026", "empty": False}}).startswith("Guarnição com tropas"))


class ShipsTests(unittest.TestCase):
    def test_the_ships_sent_leave_the_panel(self):
        runner = RaidCityRunner.__new__(RaidCityRunner)
        runner.hub = mock.Mock()
        runner.hub.get_raid_share.return_value = {"raids": 1, "total": 225}
        runner.log = mock.Mock()
        client = mock.Mock()
        client.plunder_land.return_value = {"ok": True, "travel_seconds": 600, "transporters": 96}
        inputs = {"target_city_id": "10677", "island_id": "1482", "source_city_id": "98025", "units": {"303": 30},
                  "transporters": 99, "multi_trip": False}
        with mock.patch.object(RaidCityRunner, "_get_snapshot", return_value={}), \
             mock.patch.object(RaidCityRunner, "_get_available_units", return_value={303: 30}), \
             mock.patch.object(RaidCityRunner, "_get_client", return_value=client), \
             mock.patch.object(RaidCityRunner, "_size_transporters", side_effect=lambda *a, **k: 99, create=True):
            runner._phase_send("j", "ga-1", "acc", inputs)
        runner.hub.patch_snapshot_ships.assert_called_with("ga-1", delta_transporters=-96)


if __name__ == "__main__":
    unittest.main()
