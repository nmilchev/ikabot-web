import unittest
from unittest.mock import Mock

from runners.military import TrainUnitsRunner
from runners.plunder import RaidCityRunner


class RaidTests(unittest.TestCase):
    def setUp(self):
        self.raid = RaidCityRunner(Mock(), Mock())
        self.raid.log = Mock()
        self.client = Mock()
        self.raid._get_client = Mock(return_value=self.client)
        self.snap = {"cities": [{"id": 4}, {"id": 5}, {"id": 6, "city_occupied": True}]}
        self.raid._get_snapshot = Mock(return_value=self.snap)
        self.inp = {"target_city_id": "17", "source_city_id": "4", "island_id": "22",
                    "raid_policy": {"units": {"306": 5, "308": 12}, "replenish": "all", "shortage": "wait"}}

    def send(self):
        return self.raid._phase_send("j", "g", "a", self.inp)

    def test_minimum_and_simulator(self):
        self.inp["recommended_units"] = {"308": 9, "306": 10, "310": 2}
        self.client.fetch_stationed_units.return_value = {"counts": {306: 20, 308: 20, 310: 2}}
        origin, order = self.raid._configured_force("j", self.client, self.snap, "4", self.inp, 0)
        self.assertEqual((origin, order), ("4", {306: 10, 308: 12, 310: 2}))
        self.client.fetch_stationed_units.return_value = {"counts": {306: 8, 308: 20, 310: 2}}
        self.assertEqual(self.send().reschedule_seconds, 300)
        self.client.plunder_land.assert_not_called()

    def test_stop_and_wait(self):
        self.inp.update(_trips_done=1, units={"303": 30})
        self.client.fetch_stationed_units.return_value = {"counts": {303: 300}}
        self.assertEqual(self.send().reschedule_seconds, 300)
        self.inp["raid_policy"]["shortage"] = "stop"
        self.assertFalse(self.send().reschedule_seconds)
        self.inp["_blockade_origin"] = "4"
        self.assertEqual(self.send().reschedule_inputs["_phase"], "recall_fleet")
        self.client.plunder_land.assert_not_called()

    def test_other_on_first_trip_of_second_target(self):
        self.inp.update(raid_position=2, recommended_units={"308": 35, "305": 24})
        self.inp["raid_policy"].update(shortage="other", units={"308":35, "305":24})
        self.client.fetch_stationed_units.side_effect = [
            {"counts": {308:1,305:6}}, {"counts": {308:50,305:24}}]
        self.assertEqual(self.raid._configured_force("j", self.client, self.snap, "4", self.inp, 0),
                         ("5", {308:35,305:24}))
        self.assertEqual([x.args[0] for x in self.client.fetch_stationed_units.call_args_list], [4,5])

    def test_other_skips_occupied_and_waits_if_no_city_has_the_whole_force(self):
        self.inp["raid_policy"]["shortage"] = "other"
        self.client.fetch_stationed_units.return_value = {"counts": {308:1}}
        self.assertEqual(self.send().reschedule_seconds,300)
        self.assertEqual([x.args[0] for x in self.client.fetch_stationed_units.call_args_list], [4,5])
        self.client.plunder_land.assert_not_called()

    def test_unreadable_is_not_a_confirmed_shortage(self):
        self.inp["raid_policy"]["shortage"] = "stop"
        self.client.fetch_stationed_units.side_effect = TimeoutError()
        with self.assertRaises(ValueError):
            self.raid._configured_force("j", self.client, self.snap, "4", self.inp, 1)

    def test_other_origin_uses_new_force(self):
        self.inp.update(_trips_done=1, units={"303": 30}, recommended_units={"303": 30})
        self.inp["raid_policy"]["shortage"] = "other"
        self.client.fetch_stationed_units.side_effect = [{"counts": {306: 3}}, {"counts": {306: 5, 308: 12}}]
        self.assertEqual(self.raid._configured_force("j", self.client, self.snap, "4", self.inp, 1),
                         ("5", {306: 5, 308: 12}))

    def test_loss_even_on_defeat_and_ignore_old(self):
        self.client.fetch_military_advisor.return_value = {}
        self.raid._find_latest_combat_report = Mock(return_value={"combat_id": 99, "army_lost": True})
        self.inp["_previous_reports"] = ["99"]
        self.raid._phase_check_battle("j", "g", "a", self.inp)
        self.raid.hub.raid_training.assert_not_called()
        self.raid.hub.raid_training.return_value = {}
        self.inp["_previous_reports"] = []
        self.raid._phase_check_battle("j", "g", "a", self.inp)
        self.raid.hub.raid_training.assert_called_once_with("j", combat_id=99, returning=0)


class TrainingTests(unittest.TestCase):
    def setUp(self):
        self.runner = TrainUnitsRunner(Mock(), Mock())
        self.runner.resolve_credentials = Mock(return_value={"x": 1})
        self.runner.save_game_client = Mock()
        self.client = Mock()
        self.runner.get_or_login_game_client = Mock(return_value=self.client)
        self.job = {"job_id": "j", "account_id": "a", "game_account_id": "g",
                    "inputs": {"city_id": 50, "position": 4, "mode": "once", "units": {"303": 8},
                               "raid_replacement": "combat:42"}}
        self.client.fetch_barracks_state.side_effect = [{}, {"training_queue": [{"unit_id": 303, "quantity": 5}]}]

    def test_train_only_final_reserved_amount(self):
        self.runner.hub.raid_training.side_effect = [{"remaining": {"303": 8}}, {"order": {"303": 5}, "pending": False}]
        self.assertTrue(self.runner.execute(self.job).success)
        self.client.train_units.assert_called_once_with(50, 4, {303: 5}, "troops")

    def test_unavailable_unit_does_not_hold_up_the_others(self):
        self.client.fetch_barracks_state.side_effect = [
            {"units": [{"unit_id": 303, "name": "Hoplita"}]}, {"training_queue": [{"unit_id": 303, "quantity": 5}]}]
        self.runner.hub.raid_training.side_effect = [
            {"remaining": {"303": 5, "319": 1}}, {"order": {"303": 5}, "pending": True}]
        self.assertTrue(self.runner.execute(self.job).success)
        self.runner.hub.raid_training.assert_called_with("j", units={303: 5})

    def test_no_order_on_replay(self):
        self.runner.hub.raid_training.return_value = {"remaining": {}}
        self.assertTrue(self.runner.execute(self.job).success)
        self.client.train_units.assert_not_called()

    def test_away_is_not_lost(self):
        self.job.update(raid_away={"50": {"303": 30}}, track_raid_training=True)
        self.job["inputs"] = {"city_id": 50, "position": 4, "mode": "maintain", "target_garrison": {"303": 100}}
        self.client.fetch_stationed_units.return_value = {"counts": {303: 70}}
        self.assertTrue(self.runner.execute(self.job).success)
        self.client.train_units.assert_not_called()
