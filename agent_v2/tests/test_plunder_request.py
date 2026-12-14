"""The land plunder sends what the game accepts: the source city, ajax headers and the newest actionRequest (a stale
one is answered with "Acesso restrito")."""
import unittest

from game_client.actions.military import PlunderLandAction


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class _FakeClient:
    _server_url = "https://s78-br.ikariam.gameforge.com/index.php"

    def __init__(self):
        self._action_request = "t0"
        self.calls = []
        self.session = None          # change_current_city fails quietly without a session
        self._replies = [
            [["updateGlobalData", {"actionRequest": "t1"}]],                                  # island view
            [["updateGlobalData", {"actionRequest": "t2"}],
             ["changeView", ["plunder", "<script>new missionController(40, 500, 12360, 1)</script>" + " " * 60]]],
            [["updateGlobalData", {"actionRequest": "t3"}], ["provideFeedback", [{"type": 10, "text": "ok"}]]],
        ]

    def _request(self, method, url, **kwargs):
        self.calls.append((method, dict(kwargs.get("params") or kwargs.get("data") or {}), kwargs.get("headers")))
        return _Resp(self._replies.pop(0))


class PlunderRequestTests(unittest.TestCase):
    def test_source_city_headers_and_fresh_token(self):
        client = _FakeClient()
        result = PlunderLandAction(client).execute(from_city_id=37457, to_city_id=45240, island_id=1909,
                                                    units={303: 30}, transporters=40)
        (_, island, island_headers), (_, view, _), (_, send, send_headers) = client.calls
        self.assertEqual(view["actionRequest"], "t1")          # the island view's token, not the stale one
        self.assertEqual(send["actionRequest"], "t2")
        self.assertNotIn("cityId", send)                       # the game's form has no city fields (N-342)
        self.assertNotIn("barbarianVillage", send)
        self.assertTrue(send_headers and island_headers)
        self.assertEqual(result["travel_seconds"], 12360)
        self.assertEqual(client._action_request, "t3")


_FORM = ('<form id="plunderForm" method="post">'
         '<input type="hidden" name="action" value="transportOperations">'
         '<input type="hidden" name="function" value="sendArmyPlunderSea">'
         '<input type="hidden" name="actionRequest" value="tx">'
         '<input type="hidden" name="islandId" value="1482">'
         '<input type="hidden" name="destinationCityId" value="10677">'
         '<input type="hidden" name="cargo_army_303_upkeep" value="2.7">'
         '<input type="text" name="cargo_army_303" value="0">'
         '<input type="hidden" name="cargo_army_305_upkeep" value="30">'
         '<input type="text" name="transporter" value="0"></form>')


class PlunderFormTests(unittest.TestCase):
    """N-342: the game builds the form with sendArmyPlunderSea for a city on another island; the agent sent
    sendArmyPlunderLand and got "Acesso restrito"."""

    def _send(self, html):
        client = _FakeClient()
        client._replies[1] = [["updateGlobalData", {"actionRequest": "t2"}],
                              ["changeView", ["plunder", html + "<script>new missionController(40, 500, 600, 1)</script>"]]]
        PlunderLandAction(client).execute(from_city_id=98025, to_city_id=10677, island_id=1482,
                                          units={303: 30, 305: 6}, transporters=84)
        return client.calls[-1][1]

    def test_the_form_function_and_upkeep_are_sent(self):
        send = self._send(_FORM)
        self.assertEqual(send["function"], "sendArmyPlunderSea")
        self.assertEqual(send["cargo_army_303_upkeep"], "2.7")         # the screen's, not the fixed table's
        self.assertEqual(send["cargo_army_305_upkeep"], "30")
        self.assertEqual((send["cargo_army_303"], send["cargo_army_305"], send["transporter"]), (30, 6, 84))
        self.assertEqual(send["actionRequest"], "t2")                  # the newest token, not the form's

    def test_without_a_form_it_falls_back_to_land(self):
        send = self._send("<div>" + "x" * 80 + "</div>")
        self.assertEqual(send["function"], "sendArmyPlunderLand")
        self.assertEqual(send["cargo_army_303_upkeep"], 3)


if __name__ == "__main__":
    unittest.main()
