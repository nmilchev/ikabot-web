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

    def _transport(self, **inputs):
        return Job.objects.create(account=self.account, game_account=self.ga, node=self.plan.node, action_code=2,
                                  status="scheduled", root_job_id=self.plan.pk, source_job_id=self.plan.pk,
                                  inputs_json=json.dumps({"to_city": "1", **inputs}), timeout_sec=600)

    def test_the_panel_shows_the_plans_transports_on_their_way(self):
        # one already sailing (its arrival check holds what was loaded) and one about to leave
        self._transport(monitor_mode="arrival_check", sent_resources={"wood": 10_000, "crystal": 100})
        self._transport(wood=2_000)
        self._transport(wood=99_999, to_city="2")                      # another city
        self.client.force_login(self.user)
        html = self.client.get("/game/").content.decode()
        self.assertIn("construction_en_route: 12000,", html)
        self.assertIn("A caminho p/ obra:", html)
        # wood: the two levels cost 45.000, the city has 30.000, 12.000 on the way -> 3.000 still missing
        self.assertIn("construction_reserved_local: 30000,", html)
        self.assertIn("construction_reserved_shortfall: 3000,", html)
        # crystal: cost 225, 50 in the city, 100 on the way -> 75 missing
        self.assertIn("construction_reserved_shortfall: 75,", html)

    def test_held_follows_what_the_city_has_now(self):
        self.row.reserved_local_amount = 10_000          # last written by the plan, before more wood arrived
        self.row.save()
        self.client.force_login(self.user)
        html = self.client.get("/game/").content.decode()
        self.assertIn("construction_reserved_local: 30000,", html)
