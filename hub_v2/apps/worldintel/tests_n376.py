import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot

from .models import WorldDump, WorldDumpCity, WorldDumpIsland
from .services.atlas import index


@override_settings(AGENT_TOKEN="", AGENT_ALLOWED_IPS="")
class AtlasTests(TestCase):
    def setUp(self):
        cache.clear()
        self.node = Node.objects.create(name="Agente", transport="https")
        self.account = Account.objects.create(node=self.node, label="A", email="a@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, name="A",
                                             server_id="s78-br", server_number=78, server_language="br")
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, cities=[{"id": 44}])
        self.dump = WorldDump.objects.create(account=self.account, game_account=self.ga, captured_at=timezone.now())
        self.island = WorldDumpIsland.objects.create(dump=self.dump, island_id="32", x=89, y=85,
                                                      resource_type=3, resource_level=35, wood_level=39,
                                                      miracle_type=1, miracle_level=5, name="Ilha")
        for i in range(6):
            WorldDumpCity.objects.create(dump=self.dump, island=self.island, game_city_id=str(44+i),
                                         type="city", owner_name=f"Dono{i}", name=f"Cidade{i}", ally_tag="TAG")
        WorldDumpCity.objects.create(dump=self.dump, island=self.island, type="buildplace")
        self.client.force_login(get_user_model().objects.create_superuser(username="admin", password="pw"))

    def atlas(self, **params):
        return self.client.get(reverse("worldintel:atlas"), params).json()

    def refresh(self, cities):
        return self.client.post("/api/agent/worldintel/islands/refresh/", json.dumps({
            "game_account_id": str(self.ga.pk),
            "island": {"island_id": "32", "x": 89, "y": 85, "name": "Nova", "cities": cities},
        }), content_type="application/json", HTTP_X_AGENT_TOKEN=self.node.new_agent_token,
            HTTP_X_AGENT_NODE_ID=str(self.node.pk))

    @patch("apps.worldintel.services.world_map.build_summary", side_effect=AssertionError("eager spy"))
    def test_fast_index_lookup_and_paged_cities(self, _summary):
        page = self.client.get(reverse("worldintel:islands"), {"q": "89:85"})
        self.assertContains(page, 'value="89:85"')
        data = self.atlas()
        self.assertEqual(data["rows"][0][5:12], [3, 35, 39, 1, 5, 0, 1])
        self.assertEqual(data["mine"], [self.island.pk])
        self.assertEqual(data["allies"], [self.island.pk])
        self.assertNotIn("Dono0", str(data))
        for term in ["[89:85]", "Cidade5", "Dono5", "TAG"]:
            self.assertEqual(self.atlas(q=term)["matches"], [self.island.pk])
        self.assertEqual(len(self.atlas(ids=self.island.pk)["cities"]), 6)
        self.assertEqual(self.client.get(reverse("worldintel:atlas"), {"ids": ",".join(["1"]*41)}).status_code, 400)

    def test_refresh_invalidates_cached_index_and_search(self):
        before = index(self.dump, None)
        partial = WorldDump.objects.create(account=self.account, game_account=self.ga, captured_at=timezone.now(),
                                           status="in_progress")
        response = self.refresh([{"type": "city", "name": "Colônia", "id": "100", "owner_name": "Novo"}])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(partial.islands.exists())
        after = self.atlas()
        self.assertNotEqual(before["revision"], after["revision"])
        self.assertTrue(after["rows"][0][-1])
        self.assertEqual(self.atlas(q="Dono0")["matches"], [])
        self.assertEqual(self.atlas(q="Novo")["matches"], [after["rows"][0][0]])
        self.assertContains(self.client.get(reverse("worldintel:player-detail"),
                                            {"owner_name": "Novo", "dump": self.dump.pk}), "Colônia")

    def test_invalid_reading_does_not_delete_cities(self):
        self.assertEqual(self.refresh([]).status_code, 400)
        self.assertEqual(self.island.cities.count(), 7)

