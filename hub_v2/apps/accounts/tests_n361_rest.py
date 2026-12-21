"""N-361: random rest of a sub-account -- no login for a few hours from time to time, only "Acordar agora" ends it early."""
import json
from datetime import datetime, timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.accounts.services.rest import advance, configure, wake
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job
from apps.orgs.models import Membership, Organization


def _city(wine, consumption, tradegood=2):
    return {"id": "501", "name": "Polis", "tradegood": tradegood, "wine": wine, "wine_consumption": consumption, "buildings": []}


def _owner(username, organization):
    user = get_user_model()(username=username, email=f"{username}@example.com")
    user._own_organization = True
    user.set_password("Senha-Antiga-2026!")
    user.save()
    Membership.objects.create(organization=organization, user=user, role=Membership.OWNER)
    return user


@override_settings(AGENT_ALLOWED_IPS="", ALLOWED_HOSTS=["hub.example.com", "testserver"])
class RestTests(TestCase):
    @override_settings(TIME_ZONE="America/Cuiaba")
    def test_prefer_local_night_inside_bounds(self):
        from apps.accounts.services.rest import schedule_next
        now = timezone.make_aware(datetime(2026, 12, 20, 12), timezone.get_default_timezone())
        self.ga.rest_every_min_hours, self.ga.rest_every_max_hours = 24, 48
        for _ in range(30):
            schedule_next(self.ga, now)
            self.assertTrue(24 <= (self.ga.rest_next_at - now).total_seconds()/3600 <= 48)
            self.assertNotIn(self.ga.rest_next_at.hour, range(6, 22))
        self.ga.rest_every_max_hours = 24
        schedule_next(self.ga, now)
        self.assertEqual(self.ga.rest_next_at, now + timedelta(days=1))

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name="Rest", slug="rest")
        self.user = _owner("rest", self.org)
        self.node = Node.objects.create(name="agent-rest", transport="https", organization=self.org)
        self.token = self.node.new_agent_token
        self.account = Account.objects.create(node=self.node, label="Lobby Rest", email="rest-lobby@example.com",
                                              password_enc="enc", organization=self.org)
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=361, server_id="s78-br",
                                             server_language="br", server_number=78, name="Descansado")
        self.snapshot = AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={},
                                                       base_snapshot={"gold": 1000}, cities=[_city(100000, 100)])

    def _cooldown(self):
        response = self.client.get(f"/api/agent/game-accounts/{self.ga.pk}/login-cooldown/",
                                   HTTP_X_AGENT_TOKEN=self.token, HTTP_X_AGENT_NODE_ID=str(self.node.pk))
        self.assertEqual(response.status_code, 200)
        self.ga.refresh_from_db()
        return response.json()

    def _due(self, **settings):
        configure(self.ga, enabled=True, **settings)
        GameAccount._base_manager.filter(pk=self.ga.pk).update(rest_next_at=timezone.now() - timedelta(minutes=1))
        self.ga.refresh_from_db()

    def test_off_by_default_changes_nothing(self):
        state = self._cooldown()
        self.assertEqual((state["active"], state["rest"]), (False, False))
        self.assertFalse(self.ga.rest_enabled)
        self.assertIsNone(self.ga.rest_next_at)

    def test_turning_it_on_draws_the_first_rest_within_the_interval(self):
        before = timezone.now()
        configure(self.ga, enabled=True, every=(24, 48), length=(4, 8))
        self.ga.refresh_from_db()
        self.assertTrue(before + timedelta(hours=24) <= self.ga.rest_next_at <= timezone.now() + timedelta(hours=48))
        self.assertIsNone(self.ga.rest_until)

    def test_a_due_rest_holds_the_login_and_each_answer_spreads_the_return(self):
        self._due(length=(4, 8))
        state = self._cooldown()
        self.assertTrue(state["active"] and state["rest"])
        self.assertIn("Descanso", state["reason"])
        length = self.ga.rest_until - self.ga.rest_started_at
        self.assertTrue(timedelta(hours=4) <= length <= timedelta(hours=8))
        returns = set()
        for _ in range(6):
            back = datetime.fromisoformat(self._cooldown()["blocked_until"])
            self.assertTrue(self.ga.rest_until + timedelta(minutes=5) <= back <= self.ga.rest_until + timedelta(minutes=25))
            returns.add(back)
        self.assertGreater(len(returns), 1)
        self.assertEqual(len(self.ga.rest_log), 1)

    def test_a_rest_that_is_over_draws_the_next_one(self):
        self._due()
        self._cooldown()
        GameAccount._base_manager.filter(pk=self.ga.pk).update(rest_until=timezone.now() - timedelta(minutes=1))
        state = self._cooldown()
        self.assertFalse(state["active"])
        self.assertIsNone(self.ga.rest_until)
        self.assertGreater(self.ga.rest_next_at, timezone.now() + timedelta(hours=23))
        self.assertEqual(self.ga.rest_log[0]["by"], "fim")

    def test_a_login_already_waiting_puts_the_rest_off(self):
        self._due()
        GameAccount._base_manager.filter(pk=self.ga.pk).update(login_blocked_until=timezone.now() + timedelta(hours=1))
        self.ga.refresh_from_db()
        advance(self.ga)
        self.assertIsNone(self.ga.rest_until)
        self.assertIn("login em espera", self.ga.rest_note)
        self.assertGreater(self.ga.rest_next_at, timezone.now() + timedelta(hours=1))

    def test_wine_running_out_shortens_or_puts_off_the_rest(self):
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(cities=[_city(900, 100)])       # 9 h of wine
        self._due(length=(8, 8))
        advance(self.ga)
        self.assertAlmostEqual((self.ga.rest_until - self.ga.rest_started_at).total_seconds() / 3600, 7, delta=0.05)

        wake(self.ga, by="teste")
        AccountSnapshot.objects.filter(pk=self.snapshot.pk).update(cities=[_city(300, 100)])       # 3 h of wine
        self._due(length=(4, 8))
        advance(self.ga)
        self.assertIsNone(self.ga.rest_until)
        self.assertIn("vinho acaba em Polis", self.ga.rest_note)

    def test_the_card_shows_the_rest_and_waking_brings_the_held_jobs_back(self):
        self._due()
        self._cooldown()
        until = self.ga.rest_until
        held = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=100,
                                  status="scheduled", scheduled_for=until + timedelta(minutes=12))
        later = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=100,
                                   status="scheduled", scheduled_for=until + timedelta(hours=3))
        self.client.force_login(self.user)
        page = self.client.get(reverse("game:dashboard")).content.decode()
        self.assertIn("DESCANSANDO", page)
        self.assertIn("Acordar agora", page)

        response = self.client.post(reverse("game:rest-wake"), {"game_account_id": str(self.ga.pk)})
        self.assertEqual(response.status_code, 204)
        self.assertIn("acordou", json.loads(response["HX-Trigger"])["toast"]["message"])
        self.ga.refresh_from_db()
        self.assertIsNone(self.ga.rest_until)
        held.refresh_from_db()
        later.refresh_from_db()
        self.assertLess(held.scheduled_for, timezone.now() + timedelta(minutes=9))
        self.assertEqual(later.scheduled_for, until + timedelta(hours=3))
        self.assertFalse(self._cooldown()["active"])
        cache.clear()
        self.assertNotIn("DESCANSANDO", self.client.get(reverse("game:dashboard")).content.decode())

    def test_turning_it_off_while_resting_wakes_it(self):
        self._due()
        self._cooldown()
        configure(self.ga, enabled=False, by="dono")
        self.ga.refresh_from_db()
        self.assertIsNone(self.ga.rest_until)
        self.assertIsNone(self.ga.rest_next_at)
        self.assertEqual(self.ga.rest_log[0]["by"], "dono")


class RestSettingsPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name="Blood", slug="blood")
        self.owner = _owner("dono", self.org)
        node = Node.objects.create(name="agente", organization=self.org)
        account = Account.objects.create(node=node, label="Conta 1", email="c@example.com", password_enc="x", organization=self.org)
        self.world = GameAccount.objects.create(account=account, lobby_account_id=1, server_id="s1", name="J1",
                                                server_language="br", server_number=1)
        self.client.force_login(self.owner)

    def test_each_sub_account_sets_its_own_rest(self):
        page = self.client.get("/organizacao/subcontas/").content.decode()
        self.assertIn("sem descanso", page)
        self.client.post("/organizacao/subcontas/", {"rest_world": str(self.world.pk), "rest_enabled": "1",
                                                     "every_min": "30", "every_max": "12", "length_min": "3", "length_max": "99"})
        world = GameAccount._base_manager.get(pk=self.world.pk)
        self.assertTrue(world.rest_enabled)
        self.assertEqual((world.rest_every_min_hours, world.rest_every_max_hours), (12, 30))       # swapped into order
        self.assertEqual((world.rest_length_min_hours, world.rest_length_max_hours), (3, 24))      # capped at a day
        self.assertIsNotNone(world.rest_next_at)
        self.assertIn("12–30 h · 3–24 h", self.client.get("/organizacao/subcontas/").content.decode())

        self.client.post("/organizacao/subcontas/", {"rest_world": str(self.world.pk), "every_min": "12", "every_max": "30",
                                                     "length_min": "3", "length_max": "24"})
        self.assertFalse(GameAccount._base_manager.get(pk=self.world.pk).rest_enabled)
