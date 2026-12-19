"""Rodrigo, 19/12: one proxy in use per lobby; the others are parked (still the lobby's) and go in line for a
replacement; the board shows the line and a button spends one of the replacements kept for manual use."""
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, Node
from apps.orgs.services import default_organization

from .models import AccountProxyReservation, ProxyProfile, ProxyReplacement
from .replacement import _ready, line_up, replace_now
from .services import park_extras


class OneProxyPerLobbyTests(TestCase):
    def setUp(self):
        self.org = default_organization()
        node = Node.objects.create(name="srv-one")
        self.account = Account._base_manager.create(node=node, label="lobby", email="l@example.com", password_enc="x",
                                                    organization=self.org)
        self.n = 0

    def proxy(self, reserve=True, **extra):
        self.n += 1
        p = ProxyProfile._base_manager.create(organization=self.org, provider="webshare", webshare_id=f"w{self.n}",
                                              address=f"203.0.113.{self.n}", port=9000 + self.n, active=True,
                                              last_test_status=True, **extra)
        if reserve:
            AccountProxyReservation._base_manager.create(account=self.account, proxy_profile=p)
        return p

    def test_the_others_are_parked_with_their_owner_and_queued(self):
        keep, extra, node_one = self.proxy(), self.proxy(), self.proxy(assigned_node=self.account.node)
        old = self.proxy(reserve=False, owner_account=self.account, owned_since=timezone.now())
        park_extras(self.account, keep)
        self.assertEqual(set(AccountProxyReservation._base_manager.filter(account=self.account).values_list("proxy_profile_id", flat=True)),
                         {keep.pk, node_one.pk})                       # a node's proxy is never touched
        extra.refresh_from_db()
        self.assertEqual(extra.owner_account_id, self.account.pk)
        queued = set(ProxyReplacement._base_manager.filter(state="queued", reason="extra").values_list("proxy_id", flat=True))
        self.assertEqual(queued, {extra.pk, old.pk})
        park_extras(self.account, keep)                                # asking again does not queue twice
        self.assertEqual(ProxyReplacement._base_manager.filter(state="queued").count(), 2)

    def test_an_extra_is_replaced_only_while_nobody_uses_it(self):
        keep, extra = self.proxy(), self.proxy()
        park_extras(self.account, keep)
        item = ProxyReplacement._base_manager.get(proxy=extra)
        self.assertTrue(_ready(item, timezone.now()))
        AccountProxyReservation._base_manager.create(account=self.account, proxy_profile=extra)   # the lobby took it back
        self.assertFalse(_ready(item, timezone.now()))

    def test_the_line_shows_order_and_what_waits_for_the_allowance(self):
        keep = self.proxy()
        a, b = self.proxy(), self.proxy()
        park_extras(self.account, keep)
        line = line_up({"available": 3, "total": 10})
        self.assertEqual([(i.position, i.wait) for i in line["items"]], [(1, "espera saldo"), (2, "espera saldo")])
        line = line_up({"available": 4, "total": 10})                   # 4 free - 3 kept = 1 for the hub
        self.assertEqual([i.wait for i in line["items"]], ["na próxima verificação", "espera saldo"])
        self.assertEqual(line["by_proxy"][a.pk].position, 1)

    def test_the_button_never_replaces_one_in_use(self):
        keep = self.proxy()
        ok, message = replace_now(keep)
        self.assertFalse(ok)
        self.assertIn("em uso", message)

    def test_the_button_spends_a_replacement_and_marks_it_manual(self):
        keep, extra = self.proxy(), self.proxy()
        park_extras(self.account, keep)
        client = MagicMock()
        client.subscription_plan.return_value = {"id": 1, "proxy_replacements_available": 2}
        client.replace_proxies.return_value = {"id": 77}
        client.replacement.return_value = {"state": "completed"}
        with patch("apps.settings_app.views._get_encrypted_setting", return_value="k"), \
                patch("core.webshare.WebshareClient", return_value=client), patch("time.sleep"), \
                patch("apps.proxy.services.sync_webshare") as sync:
            ok, _ = replace_now(extra)
        self.assertTrue(ok)
        client.replace_proxies.assert_called_once()
        item = ProxyReplacement._base_manager.get(proxy=extra)
        self.assertEqual((item.reason, item.state), ("manual", "completed"))
        sync.assert_called_once()

    def test_no_free_replacement_no_request(self):
        keep, extra = self.proxy(), self.proxy()
        park_extras(self.account, keep)
        client = MagicMock()
        client.subscription_plan.return_value = {"id": 1, "proxy_replacements_available": 0}
        with patch("apps.settings_app.views._get_encrypted_setting", return_value="k"), \
                patch("core.webshare.WebshareClient", return_value=client):
            ok, _ = replace_now(extra)
        self.assertFalse(ok)
        client.replace_proxies.assert_not_called()


class RecoveredLoginFailureTests(OneProxyPerLobbyTests):
    """eusk8lf, 19/12: the first proxy failed at login (in line), the second came; the first works again."""

    def _flag(self, proxy):
        return ProxyReplacement._base_manager.create(proxy=proxy, proxy_label=f"P{proxy.pk}", address=proxy.address,
                                                     reason="login", account=self.account)

    def test_the_one_without_a_pending_failure_stays_in_use(self):
        from .services import reserve_lobby_proxies

        first = self.proxy()
        second = self.proxy(reserve=False, owner_account=self.account, owned_since=timezone.now())   # parked, its own
        self._flag(first)
        self.assertEqual(reserve_lobby_proxies(account=self.account), [second])          # comes back
        self.assertEqual(list(AccountProxyReservation._base_manager.filter(account=self.account)
                              .values_list("proxy_profile_id", flat=True)), [second.pk])
        self.assertEqual(ProxyReplacement._base_manager.get(proxy=first).reason, "login")   # the flagged one leaves

    def test_a_failure_that_passed_leaves_the_line_while_in_use_and_turns_extra_when_parked(self):
        from .replacement import _queue_stuck

        in_use = self.proxy()
        parked = self.proxy(reserve=False, owner_account=self.account, owned_since=timezone.now())
        a, b = self._flag(in_use), self._flag(parked)
        _queue_stuck(timezone.now())
        a.refresh_from_db(); b.refresh_from_db()
        self.assertEqual((a.state, a.error), ("dropped", "voltou a funcionar"))
        self.assertEqual((b.state, b.reason), ("queued", "extra"))
