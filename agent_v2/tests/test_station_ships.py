"""N-403: troops with no merchant ship free wait, and never take the ships the raids keep."""
import unittest
from unittest import mock

import requests

import game_client.client  # noqa: F401 - loads the actions first (import order)
import job_executor
from game_client.exceptions import ActionError
from runners.base import RunnerResult
from runners.military import StationUnitsRunner

FULL = ActionError("Game error: Os seus barcos de comércio não têm espaço suficiente!", action="station")


class StationShipsTests(unittest.TestCase):
    def run_it(self, *, held=0, free=50, same_island=False, error=None, **inputs):
        r = StationUnitsRunner.__new__(StationUnitsRunner)
        r.hub = mock.Mock()
        r.hub.get_snapshot.return_value = {"base_snapshot": {"free_transporters": free}, "cities": [
            {"id": 1, "island_id": 10}, {"id": 2, "island_id": 10 if same_island else 20}]}
        r.log = mock.Mock()
        r.resolve_credentials = mock.Mock(return_value={"x": 1})
        self.client = mock.Mock()
        self.client.station_units.side_effect = error
        self.client.station_units.return_value = {"eta_seconds": 60}
        r.get_or_login_game_client = mock.Mock(return_value=self.client)
        r.save_game_client = mock.Mock()
        r.interaction_gate = mock.Mock(return_value=None)
        r.interaction_sent = mock.Mock()
        r.is_ip_sharing_refusal = mock.Mock(return_value=False)
        r._patch_snapshot_after_station = mock.Mock()
        r.ships_held = mock.Mock(return_value=held)
        return r.execute({"job_id": "j", "account_id": "a", "game_account_id": "g", "inputs": {
            "from_city_id": 1, "to_city_id": 2, "units": {"303": 300}, **inputs}})

    def test_no_ship_waits(self):
        result = self.run_it(error=FULL)
        self.assertTrue(result.success)
        self.assertEqual(result.reschedule_seconds, 900)
        self.assertEqual(result.reschedule_inputs["units"], {"303": 300})

    def test_the_manter_sends_its_own_again(self):
        result = self.run_it(error=FULL, from_maintain=True)
        self.assertTrue(result.success)
        self.assertFalse(result.reschedule_seconds)

    def test_other_errors_still_fail(self):
        self.assertFalse(self.run_it(error=ActionError("Game error: outra coisa", action="station")).success)

    def test_the_raids_ships_stay(self):
        self.assertEqual(self.run_it(held=49).reschedule_seconds, 900)
        self.client.station_units.assert_not_called()
        self.assertFalse(self.run_it(held=20).reschedule_seconds)
        self.client.station_units.assert_called_once()

    def test_same_island_needs_no_ship(self):
        self.assertFalse(self.run_it(held=50, same_island=True).reschedule_seconds)
        self.client.station_units.assert_called_once()


class QueueWithoutTargetTests(unittest.TestCase):
    def finish(self, inputs, code=409):
        hub = mock.Mock()
        hub.reschedule_job.side_effect = requests.HTTPError("refused", response=mock.Mock(status_code=code))
        runner = mock.Mock()
        runner.return_value.execute.return_value = RunnerResult(success=True, reschedule_seconds=30, reschedule_inputs=inputs)
        sessions = mock.MagicMock()
        with mock.patch.object(job_executor, "get_runner", return_value=runner), \
             mock.patch.object(job_executor, "HubClient", return_value=hub), \
             mock.patch.object(job_executor, "JobHeartbeatThread"):
            try:
                job_executor.execute_job_payload({"job_id": "j", "action_code": 1008, "account_id": "a", "game_account_id": "g",
                                                  "inputs": {}}, sessions)
            except requests.HTTPError:
                pass
        return hub.report_status.call_args.kwargs["status"]

    def test_the_raid_ends_well_when_no_city_is_left(self):
        self.assertEqual(self.finish({"_advance_raid": True}), "finished")
        self.assertEqual(self.finish({"_phase": "send"}), "error")
        self.assertEqual(self.finish({"_advance_raid": True}, code=404), "error")


if __name__ == "__main__":
    unittest.main()
