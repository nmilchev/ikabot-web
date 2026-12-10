"""N-329: the units in the barracks/shipyard queue, shown in the game panel's Military tab."""
import time

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.game.views.dashboard import _short_eta, _training_by_city

CITIES = [{"id": 1, "name": "Reidan", "x": 1, "y": 1, "tradegood": 1, "buildings": []},
          {"id": 2, "name": "Winston", "x": 2, "y": 2, "tradegood": 2, "buildings": []}]
MILITARY = {"troops": {"Hoplita": 100}, "fleet": {},
            "by_city": [{"city_id": 1, "troops": {"Hoplita": 100}, "fleet": {}}]}


def _queue(now):
    return {"read_at": now, "cities": {
        "1": [{"unit": "Hoplita", "unit_id": 303, "quantity": 300, "order": 1, "ends_at": now + 4 * 3600 + 8 * 60},
              {"unit": "Espadachim", "unit_id": 302, "quantity": 180, "order": 1, "ends_at": now + 4 * 3600 + 8 * 60},
              {"unit": "Hoplita", "unit_id": 303, "quantity": 30, "order": 2, "ends_at": now + 5 * 3600 + 50 * 60}],
        "2": [{"unit": "Morteiro", "unit_id": 305, "quantity": 12, "order": 1, "ends_at": now - 5}],   # already ended
    }}


def _moves(now):
    def move(origin, target, troops=None, fleet=None, returning=False, left=3600):
        return {"event_id": f"{origin[0]}-{target[0]}-{left}", "event_time": now + left, "mission": "deployarmy",
                "mission_text": "Estacionar tropas (em curso)", "is_returning": returning, "is_hostile": False,
                "origin": {"name": origin[0], "cityId": origin[1], "avatarName": origin[2]},
                "target": {"name": target[0], "cityId": target[1], "avatarName": target[2]},
                "troops": troops or {}, "fleet": fleet or {}}
    reidan, winston, polis = ("Reidan", 1, "Greed"), ("Winston", 2, "Greed"), ("Polis", 999, "Condor")
    return {"captured_at": now, "time_now": now, "movement_details": [
        move(winston, reidan, troops={"phalanx": 40}, left=1800),          # between one's own cities
        move(reidan, polis, troops={"phalanx": 50}, left=7200),            # to a city of someone else
        move(reidan, polis, fleet={"flamethrower": 4}, left=7200),
    ]}


class TrainingQueueOnThePanelTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(self.user)
        node = Node.objects.create(name="agente", transport="https")
        self.account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Jogador")
        self.now = int(time.time())
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military=MILITARY, cities=CITIES,
                                       base_snapshot={"training_queue_troops": _queue(self.now)},
                                       movements=_moves(self.now))

    def test_each_order_stays_apart_soonest_first(self):
        by_city = _training_by_city({"training_queue_troops": _queue(self.now)}, "training_queue_troops", now=self.now)
        self.assertEqual([(o["quantity"], o["eta"]) for o in by_city[1]["Hoplita"]], [(300, "4h08"), (30, "5h50")])
        self.assertEqual(by_city[1]["Hoplita"][1]["ends_at"], self.now + 5 * 3600 + 50 * 60)   # the page counts down from it
        self.assertNotIn(2, by_city)                       # its order ended: the units are in the garrison now

    def test_the_short_time(self):
        self.assertEqual([_short_eta(s) for s in (10, 20 * 60, 3600, 4 * 3600 + 8 * 60, 26 * 3600)],
                         ["1m", "20m", "1h00", "4h08", "1d02h"])

    def _card(self):
        response = self.client.get("/game/")
        card = next(c for c in response.context["account_cards"] if str(c["game_account_id"]) == str(self.ga.pk))
        return response.content.decode(), card

    def test_the_cells_carry_marks_and_each_order_for_the_hover_card(self):
        html, card = self._card()
        reidan = next(c for c in card["cities"] if c["id"] == 1)
        hoplite = reidan["troop_rows"][0]["cells"][[u["name"] for u in card["troop_columns"]].index("Hoplita")]
        self.assertEqual((hoplite["count"], hoplite["train"], hoplite["in"], hoplite["out"]), (100, 330, 40, 50))
        self.assertEqual([(o["q"], o["o"]) for o in hoplite["tip"]["train"]], [(300, 1), (30, 2)])   # each order apart
        self.assertEqual(hoplite["tip"]["in"][0]["p"], "Winston")
        self.assertEqual(hoplite["tip"]["out"][0]["p"], "Polis (Condor)")
        self.assertIn(">+330</b>", html)
        self.assertIn(">↘40</b>", html)
        self.assertIn(">↗50</b>", html)
        self.assertIn("+180", html)                         # a unit only in training still gets its column
        self.assertIn("+510 em treino", html)
        self.assertIn('x-if="mt"', html)                    # the hover card
        self.assertEqual(card["troop_display_total"], 100)  # the garrison total does not count what trains or moves

    def test_a_city_of_someone_else_gets_its_row(self):
        html, card = self._card()
        self.assertEqual([(r["name"], r["player"], r["total"]) for r in card["troop_away"]], [("Polis", "Condor", 50)])
        self.assertEqual([(r["name"], r["total"]) for r in card["fleet_away"]], [("Polis", 4)])
        self.assertIn('<tr class="away">', html)
        names = [u["name"] for u in card["fleet_columns"]]
        self.assertIn("Lança-Chamas", names)

    def test_a_full_status_keeps_the_queue(self):
        snapshot = AccountSnapshot.objects.get(game_account=self.ga)
        from rest_framework.test import APIRequestFactory, force_authenticate
        from apps.game.api.agent import UpdateSnapshotView
        request = APIRequestFactory().post("/api/agent/snapshots", {
            "game_account_id": str(self.ga.pk), "base_snapshot": {"gold": 5}, "cities": CITIES, "military": MILITARY,
        }, format="json")
        force_authenticate(request, user=self.user)
        UpdateSnapshotView.as_view(authentication_classes=[], permission_classes=[])(request)
        snapshot.refresh_from_db()
        self.assertEqual(snapshot.base_snapshot["gold"], 5)
        self.assertEqual(snapshot.base_snapshot["training_queue_troops"]["cities"]["1"][0]["quantity"], 300)
