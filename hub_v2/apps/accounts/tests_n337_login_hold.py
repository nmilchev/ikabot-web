"""N-337: the login wait of an account on the Painel do Jogo — a band on the card that says why, since when and until when."""
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.accounts.services.login_hold import login_hold
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job

HUB_502 = "502 Server Error: Bad Gateway for url: https://hub.example.com/api/agent/blackbox-token/"


@override_settings(AGENT_ALLOWED_IPS="", ALLOWED_HOSTS=["hub.example.com", "testserver"])
class LoginHoldTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="hold", email="hold@example.com", password="secret123")
        self.node = Node.objects.create(name="agent-hold", transport="https")
        self.token = self.node.new_agent_token
        self.account = Account.objects.create(node=self.node, label="Lobby Hold",
                                              email="hold-lobby@example.com", password_enc="enc")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=337, server_id="s78-br",
                                             server_language="br", server_number=78, name="Lord A3134")
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={},
                                       base_snapshot={"gold": 1000, "attack_alert_state": {"hostile_count": 0}},
                                       cities=[{"id": "501", "name": "Polis", "tradegood": 1, "buildings": []}])

    def _report(self, mode, reason):
        response = self.client.post(f"/api/agent/game-accounts/{self.ga.pk}/login-cooldown/",
                                    data=json.dumps({"mode": mode, "reason": reason}),
                                    content_type="application/json", HTTP_X_AGENT_TOKEN=self.token,
                                    HTTP_X_AGENT_NODE_ID=str(self.node.pk))
        self.assertEqual(response.status_code, 200)
        self.ga.refresh_from_db()

    def _page(self):
        cache.clear()
        self.client.force_login(self.user)
        return self.client.get(reverse("game:dashboard")).content.decode()

    def test_the_hub_failing_is_told_apart_from_the_proxy(self):
        before = timezone.now()
        self._report("record_proxy", HUB_502)
        self.assertEqual(self.ga.login_block_kind, "proxy")
        self.assertGreaterEqual(self.ga.login_blocked_at, before)
        hold = login_hold(self.ga)
        self.assertEqual((hold["code"], hold["label"], hold["failures"]), ("hub", "Hub fora do ar por instantes", 1))
        self.assertEqual(hold["next_wait"], "2h")

        self._report("record_proxy", "ProxyError('Unable to connect to proxy')")
        self.assertEqual(login_hold(self.ga)["label"], "Proxy não respondeu")

    def test_each_kind_says_its_reason_and_next_wait(self):
        self._report("record_conflict", "Conflito no login: status=409")
        hold = login_hold(self.ga)
        self.assertEqual((hold["label"], hold["next_wait"]), ("Login aberto em outro lugar", "20 min"))
        self._report("clear", "")
        self._report("record_400", "loginLink falhou: status=400")
        hold = login_hold(self.ga)
        self.assertEqual((hold["label"], hold["next_wait"]), ("Jogo recusou o login", "2h"))

    def test_an_older_wait_without_kind_or_start_is_still_explained(self):
        until = timezone.now() + timedelta(minutes=40)
        GameAccount.objects.filter(pk=self.ga.pk).update(login_blocked_until=until, login_block_backoff_hours=2,
                                                         login_block_reason="Conflito no login: status=409")
        self.ga.refresh_from_db()
        hold = login_hold(self.ga)
        self.assertEqual(hold["code"], "conflict")
        self.assertEqual(hold["since"], until - timedelta(minutes=20))

    def test_the_card_shows_the_band_while_the_wait_lasts(self):
        self._report("record_proxy", HUB_502)
        Job.objects.create(account=self.account, game_account=self.ga, node=self.account.node, action_code=702,
                           status="scheduled", scheduled_for=timezone.now() + timedelta(hours=1))
        page = self._page()
        self.assertIn("LOGIN EM ESPERA", page)
        self.assertIn('data-login-hold="hub"', page)
        self.assertIn("1 job aguardando", page)
        self.assertIn("1ª falha", page)

        self._report("clear", "")
        self.assertIsNone(self.ga.login_blocked_at)
        self.assertEqual(self.ga.login_block_kind, "")
        self.assertNotIn("LOGIN EM ESPERA", self._page())

    def test_an_ended_wait_shows_nothing(self):
        GameAccount.objects.filter(pk=self.ga.pk).update(login_blocked_until=timezone.now() - timedelta(minutes=1),
                                                         login_block_backoff_hours=1, login_block_reason=HUB_502)
        self.ga.refresh_from_db()
        self.assertIsNone(login_hold(self.ga))
        self.assertNotIn("LOGIN EM ESPERA", self._page())
