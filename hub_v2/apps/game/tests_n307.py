"""N-307: production pace and projection in the gold and resources KPI windows."""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot


def _city(cid, tradegood, wood, wine, cap, wood_h, lux_h, wine_use):
    return {"id": str(cid), "name": f"Cidade {cid}", "tradegood": tradegood, "x": 1, "y": 1, "buildings": [],
            "population": 1000, "wood": wood, "wine": wine, "marble": 0, "crystal": 0, "sulfur": 0,
            "warehouse_capacity": cap, "resource_production_per_hour": wood_h,
            "tradegood_production_per_hour": lux_h, "wine_consumption": wine_use}


class ResourcePaceTests(TestCase):
    def setUp(self):
        cache.clear()
        user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(user)
        node = Node.objects.create(name="agente", transport="https")
        account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        ga = GameAccount.objects.create(account=account, lobby_account_id=1, server_id="s1-br",
                                        server_language="br", server_number=1, name="Jogador")
        AccountSnapshot.objects.create(account=account, game_account=ga, military={},
                                       base_snapshot={"gold": 1000, "income": 500},
                                       cities=[_city(1, 1, 9_000, 4_000, 10_000, 500, 300, 100)])

    def test_each_city_carries_stock_limit_and_pace_per_resource(self):
        response = self.client.get("/game/")
        city = response.context["resource_modal_data"][0]["cities"][0]
        rows = {row[0]: row for row in city["res"]}
        self.assertEqual(rows["wood"][1:4], [9_000, 10_000, 500])
        self.assertEqual(rows["wood"][4], 2)                       # 1000 left at 500/h
        self.assertEqual(rows["wine"][3], 200)                     # 300 produced, 100 served in the tavern
        self.assertEqual(city["cap_key"], "wood")

    def test_the_windows_show_pace_and_projection(self):
        html = self.client.get("/game/").content.decode()
        self.assertIn("resourceRates()", html)
        self.assertIn("projectionHorizonLabel()", html)
        self.assertIn("goldFlow()", html)
