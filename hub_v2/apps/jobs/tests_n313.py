"""N-313: cargo that arrives for a construction plan is held at once (up to the cost of the city's next two
levels), and the game panel shows what is still on its way for the work."""
import json
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.api.agent import ConstructionReservationSyncView
from apps.jobs.models import ConstructionResourceReservation, Job
from apps.jobs.tests_n309 import PLAN, _city


class ArrivalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        node = Node.objects.create(name="agente", transport="https")
        self.account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s1-br",
                                             server_language="br", server_number=1, name="Greed")
        # the shrine builds 20 -> 21: the window is 22 + 23 = 45.000 wood; 30.000 in the city
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={}, base_snapshot={},
                                       cities=[_city(20, upgrading=True)])
        self.plan = Job.objects.create(account=self.account, game_account=self.ga, node=node, action_code=1002, status="scheduled",
                                       inputs_json=json.dumps({"construction_plan_steps": PLAN}), timeout_sec=1800)
        self.row = ConstructionResourceReservation.objects.create(
            job=self.plan, account=self.account, game_account=self.ga, city_id="1", city_name="Reinhardt",
            resource="wood", reserved_local_amount=30_000, shortfall_amount=0)

    def _arrive(self, **resources):
        request = SimpleNamespace(data={"mode": "apply_arrival", "city_id": "1", "resources": resources})
        return ConstructionReservationSyncView().post(request, self.plan.pk)

    def test_what_arrives_is_held_at_once(self):
        self._arrive(wood=10_000)
        self.row.refresh_from_db()
        self.assertEqual(self.row.reserved_local_amount, 40_000)

    def test_never_more_than_the_two_levels_cost(self):
        self._arrive(wood=100_000)
        self.row.refresh_from_db()
        self.assertEqual(self.row.reserved_local_amount, 45_000)

    def test_what_was_still_missing_goes_down_too(self):
        self.row.reserved_local_amount, self.row.shortfall_amount = 20_000, 5_000
        self.row.save()
        self._arrive(wood=8_000)
        self.row.refresh_from_db()
        self.assertEqual((self.row.reserved_local_amount, self.row.shortfall_amount), (28_000, 0))

    def test_a_resource_the_work_does_not_hold_stays_free(self):
        self._arrive(sulfur=5_000)
        self.assertFalse(ConstructionResourceReservation.objects.filter(resource="sulfur").exists())

    def test_the_panel_shows_what_is_on_its_way(self):
        self.client.force_login(self.user)
        html = self.client.get("/game/").content.decode()
        self.assertIn("construction_en_route: 15000,", html)        # 45.000 − 30.000 held − 0 missing
        self.assertIn("A caminho p/ obra:", html)
