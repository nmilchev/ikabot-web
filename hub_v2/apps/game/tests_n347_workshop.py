"""N-347: the unit box of the game panel (as the game shows a unit, with the Workshop's levels), the ships' cargo
from those levels, and the crystal the Melhorar Unidades job holds for its next improvement."""
import json

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.game.services.workshop import ship_capacity, unit_card, workshop_reservations
from apps.jobs.models import Job
from apps.jobs.views.create import upgrade_units_inputs

SWORD = "https://gf1.geo.gfsrv.net/cdn56/sword.png"
READING = {"read_at": "2026-12-17T10:00:00+00:00", "units": {
    "301": {"name": "Fundeiro", "branches": [
        {"key": "offensive", "stat": "Dano", "level": 5, "effect": 25, "image": SWORD, "next": None},
        {"key": "defensive", "stat": "Armadura", "level": 3, "effect": 15, "image": "http://evil.example/x.png", "next": None}]},
    "204": {"name": "Cargueiro", "branches": [{"key": "capacity", "stat": "Carga", "level": 2, "effect": 1000, "next": None}]},
}}
CITIES = [{"id": 1, "name": "Atenas", "x": 50, "y": 41, "tradegood": 3, "crystal": 1500, "buildings": []}]


class UnitCardTests(TestCase):
    def test_laid_out_as_the_game_shows_the_unit(self):
        card = unit_card({"workshop": READING}, "Fundeiro")
        self.assertEqual(card["levels"], "+5 / +3")
        stats = {s["k"]: (s["v"], s["up"]) for s in card["stats"]}
        self.assertEqual(stats["Pontos de vida"], (160, 0))
        self.assertEqual(stats["Armadura"], ("-", 15))
        self.assertEqual(stats["Velocidade"], (90, 0))
        weapons = [(w["name"], w["damage"], w["up"], w["precision"], w["ammo"]) for w in card["weapons"]]
        self.assertEqual(weapons, [("Punhal", 40, 25, 60, 0), ("Estilingue", 60, 25, 20, 5)])   # the attack counts for both
        self.assertEqual(card["weapons"][0]["img"], SWORD)

    def test_only_the_games_own_pictures(self):
        card = unit_card({"workshop": READING}, "Fundeiro")
        self.assertEqual([b["image"] for b in card["branches"]], [SWORD, ""])

    def test_the_cargo_ships_show_their_cargo_and_no_weapons(self):
        card = unit_card({"workshop": READING}, "Cargueiro")
        self.assertEqual(card["levels"], "+2")
        self.assertEqual(card["weapons"], [])
        self.assertEqual({s["k"]: (s["v"], s["up"]) for s in card["stats"]}["Carga"], (50_000, 1000))


class ShipCapacityTests(TestCase):
    def test_cargo_grows_with_the_workshop_level(self):
        self.assertEqual(ship_capacity({}), {"merchant": 500, "freighter": 50_000})
        self.assertEqual(ship_capacity({"unit_improvements": {"201": {"capacity": 3}, "204": {"capacity": 2}}}),
                         {"merchant": 560, "freighter": 51_000})

    def test_the_form_keeps_the_cargo_branch(self):
        inputs = upgrade_units_inputs({"unit_targets_json": json.dumps([
            {"key": "cargueiro", "attack_max": None, "defense_max": None, "capacity_max": 4},
            {"key": "hoplita", "attack_max": 0, "defense_max": None}])})
        self.assertEqual(inputs["unit_targets"], [
            {"key": "cargueiro", "attack_max": None, "defense_max": None, "capacity_max": 4},
            {"key": "hoplita", "attack_max": 0, "defense_max": None}])


class CrystalHoldTests(TestCase):
    def setUp(self):
        cache.clear()
        self.node = Node.objects.create(name="agente", transport=Node.TRANSPORT_HTTPS)
        self.key = self.node.new_agent_token
        self.account = Account.objects.create(node=self.node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br", server_language="br",
                                             server_number=78, name="Pantera")
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, cities=CITIES, military={},
                                       base_snapshot={"workshop": READING})
        self.job = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=1203,
                                      status="scheduled", inputs_json=json.dumps({"workshop_reservations": {
                                          "1": {"city_name": "Atenas", "crystal": 4000, "label": "Fundeiro - Dano 6"}}}))

    def test_only_the_active_job_holds(self):
        self.assertEqual(workshop_reservations([self.ga.pk]),
                         {str(self.ga.pk): {"1": {"crystal": 4000, "label": "Fundeiro - Dano 6"}}})
        Job.objects.filter(pk=self.job.pk).update(status="finished")
        self.assertEqual(workshop_reservations([self.ga.pk]), {})

    def test_transports_see_the_held_crystal(self):
        response = self.client.get(reverse("agent-jobs:construction-reservations", args=[self.ga.pk]),
                                   HTTP_X_AGENT_TOKEN=self.key, HTTP_X_AGENT_NODE_ID=str(self.node.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reservations"]["1"]["crystal"], 4000)

    def test_the_city_panel_says_how_much_and_for_what(self):
        user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(user)
        html = self.client.get("/game/").content.decode()
        self.assertIn("workshop_reserved_local: 1500", html)       # what the city has
        self.assertIn("workshop_reserved_shortfall: 2500", html)   # the rest
        self.assertIn("workshop_label: 'Fundeiro \\u002D Dano 6'", html)   # escaped for the script
