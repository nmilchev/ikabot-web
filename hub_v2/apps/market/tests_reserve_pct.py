from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.orgs.models import Membership
from apps.orgs.services import default_organization

from .services import buyer_market_gold_position


class ReservePercentTests(TestCase):
    """Estoque mín. and Res. Ouro as a percentage: of each city's warehouse and of the account's gold."""

    def setUp(self):
        self.org = default_organization()
        self.user = get_user_model().objects.create_user("rpct", "rpct@example.com", "x")
        Membership.objects.update_or_create(organization=self.org, user=self.user, defaults={"role": Membership.OWNER})
        node = Node.objects.create(name="node-rpct")
        account = Account.objects.create(node=node, label="lobby", email="l@example.com", password_enc="enc")
        self.ga = GameAccount.objects.create(account=account, lobby_account_id=1, server_id="s1-br",
                                             server_language="br", server_number=1, name="Conta")

    def test_units_keep_working_as_before(self):
        self.ga.market_min_stock, self.ga.market_min_gold = 5000, 200000
        self.assertEqual(self.ga.min_stock_for(150000), 5000)
        self.assertEqual(self.ga.min_gold_for(1_000_000), 200000)

    def test_a_percentage_follows_each_warehouse_and_the_gold(self):
        self.ga.market_min_stock, self.ga.market_min_stock_pct = 10, True
        self.ga.market_min_gold, self.ga.market_min_gold_pct = 25, True
        self.assertEqual(self.ga.min_stock_for(150000), 15000)
        self.assertEqual(self.ga.min_stock_for(40000), 4000)
        self.assertEqual(self.ga.min_gold_for(2_000_000), 500000)

    def test_a_warehouse_not_read_yet_never_means_sell_everything(self):
        self.ga.market_min_stock, self.ga.market_min_stock_pct = 10, True
        self.assertEqual(self.ga.min_stock_for(0), 5000)

    def test_the_gold_position_uses_the_percentage(self):
        self.ga.market_min_gold, self.ga.market_min_gold_pct = 20, True
        self.ga.save()
        AccountSnapshot.objects.create(game_account=self.ga, account=self.ga.account, base_snapshot={"gold": 3_000_000})
        self.assertEqual(buyer_market_gold_position(self.ga)["minimum"], 600000)

    def test_the_table_switches_between_units_and_percentage(self):
        self.client.force_login(self.user)
        self.client.post(f"/accounts/game-account/{self.ga.pk}/market-stock-limit/", {"market_min_stock": 150, "unit": "pct"})
        self.ga.refresh_from_db()
        self.assertEqual((self.ga.market_min_stock, self.ga.market_min_stock_pct), (100, True))
        self.client.post(f"/accounts/game-account/{self.ga.pk}/market-stock-limit/", {"market_min_stock": 8000, "unit": "abs"})
        self.ga.refresh_from_db()
        self.assertEqual((self.ga.market_min_stock, self.ga.market_min_stock_pct), (8000, False))
