"""N-356: when a general market purchase lacks free gold, the account sells what passes the warehouse percentage to the
buy requests (sale job 813), only until the gold that is missing; never the resource it is buying."""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job

from . import home
from .models import PublicMarketOrder, PublicMarketPurchase, SurplusSale
from .public_buy import create_order
from .surplus import gold_gap, plan_sale, price_estimate, surplus


def _city(cid, name, *, bo=True, **stock):
    city = {"id": cid, "name": name, "x": 10, "y": 10, "warehouse_capacity": 100000,
            "buildings": [{"building": "branchOffice", "position": 4, "level": 10}] if bo else []}
    city.update({key: stock.get(key, 0) for key in ("wood", "wine", "marble", "crystal", "sulfur")})
    return city


@override_settings(AGENT_TOKEN="test-agent-token", AGENT_ALLOWED_IPS="")
class SurplusSwapTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.node = Node.objects.create(name="agente", agent_version="0.6.20")
        self.account = Account.objects.create(node=self.node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Construtor",
                                             open_for_public_market=True, public_market_max_price=20,
                                             market_min_gold=100000, surplus_swap_enabled=True, surplus_swap_pct=80)
        self.snap = AccountSnapshot.objects.create(
            account=self.account, game_account=self.ga, military={}, base_snapshot={"gold": 100000},
            cities=[_city(10, "Porto", sulfur=95000, wood=85000, marble=1000), _city(11, "Vila", bo=False, sulfur=99000)])

    def _api(self, method, path, data=None):
        kwargs = {"HTTP_X_AGENT_TOKEN": "test-agent-token", "HTTP_X_AGENT_NODE_ID": str(self.node.pk)}
        if method == "get":
            return self.client.get(f"/api/agent/market/{path}", **kwargs)
        return self.client.post(f"/api/agent/market/{path}", data=json.dumps(data or {}),
                                content_type="application/json", **kwargs)

    def test_surplus_is_what_passes_the_percentage_in_a_city_with_a_market(self):
        rows = surplus(self.ga)
        self.assertEqual([(r["city_id"], r["resource_idx"], r["amount"]) for r in rows], [(10, 4, 15000), (10, 0, 5000)])
        self.assertEqual(surplus(self.ga, exclude={4})[0]["resource_idx"], 0)

    def test_no_gold_sells_the_largest_surplus_only_until_the_gold_missing(self):
        result = create_order(self.ga, target_city_id=10, resource_idx=2, amount_needed=4000, amount_target=5000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_gold")
        self.assertIn("vendendo até 15.000 de enxofre de Porto para juntar 80.000 de ouro", result["detail"])
        sale = SurplusSale.objects.get()
        self.assertEqual((sale.resource_idx, sale.for_resource_idx, sale.gold_target, sale.amount_max), (4, 2, 80000, 15000))
        inputs = json.loads(Job.objects.get(action_code=813).inputs_json)
        self.assertEqual(inputs["surplus_sale_id"], str(sale.pk))
        self.assertEqual((inputs["branchoffice_pos"], inputs["keep_pct"]), (4, 80))
        # asked again while it sells: the same sale, no second one
        create_order(self.ga, target_city_id=10, resource_idx=2, amount_needed=4000, amount_target=5000)
        self.assertEqual(SurplusSale.objects.count(), 1)

    def test_free_gold_short_of_the_cost_opens_the_order_and_sells_the_rest(self):
        self.snap.base_snapshot = {"gold": 150000}
        self.snap.save()
        result = create_order(self.ga, target_city_id=10, resource_idx=2, amount_needed=5000, amount_target=5000)
        self.assertTrue(result["ok"])
        sale = SurplusSale.objects.get()
        self.assertEqual(sale.gold_target, 5000 * 20 - 50000)
        self.assertEqual(sale.order_id, PublicMarketOrder.objects.get().pk)

    def test_nothing_is_sold_when_the_swap_is_off_or_the_agent_is_old(self):
        self.ga.surplus_swap_enabled = False
        self.ga.save()
        self.assertIsNone(plan_sale(self.ga, for_resource_idx=2, gold_needed=1000))
        self.ga.surplus_swap_enabled = True
        self.ga.save()
        self.node.agent_version = "0.6.19"
        self.node.save()
        self.ga.account.refresh_from_db()
        self.assertIsNone(plan_sale(self.ga, for_resource_idx=2, gold_needed=1000))
        self.assertFalse(SurplusSale.objects.exists())

    def test_a_resource_being_bought_is_never_sold(self):
        PublicMarketOrder.objects.create(game_account=self.ga, resource_idx=4, target_city_id=10, buyer_city_id=10,
                                         amount_target=5000)
        sale = plan_sale(self.ga, for_resource_idx=2, gold_needed=1000)
        self.assertEqual(sale.resource_idx, 0)

    def test_price_estimate_uses_the_limit_then_what_was_paid(self):
        self.assertEqual(price_estimate(self.ga, 2), 20)
        self.ga.public_market_max_price = 0
        self.ga.save()
        order = PublicMarketOrder.objects.create(game_account=self.ga, resource_idx=2, target_city_id=10, buyer_city_id=10)
        from django.utils import timezone
        PublicMarketPurchase.objects.create(order=order, seller_city_id=5, amount=1000, unit_price=17, total_gold=17000,
                                            bought_at=timezone.now())
        self.assertEqual(price_estimate(self.ga, 2), 17)
        self.assertEqual(gold_gap(self.ga, resource_idx=2, amount=1000,
                                  position={"current": 110000, "reserved": 0, "minimum": 100000}), 7000)

    def test_the_agent_records_each_buyer_and_finishes(self):
        sale = plan_sale(self.ga, for_resource_idx=2, gold_needed=80000)
        state = self._api("get", f"surplus-sales/{sale.pk}/").json()
        self.assertEqual((state["status"], state["gold_target"], state["amount_max"]), ("open", 80000, 15000))
        self.assertEqual(self._api("post", f"surplus-sales/{sale.pk}/", {
            "buyer_city_id": 900, "buyer_city": "Longe", "buyer_player": "Fulano", "amount": 6000, "unit_price": 14,
            "ships": 12}).status_code, 201)
        self._api("post", f"surplus-sales/{sale.pk}/finish/", {"status": "done", "reason": "vendeu 6.000"})
        sale.refresh_from_db()
        self.assertEqual((sale.amount_sold, sale.gold_received, sale.status), (6000, 84000, "done"))
        other = Node.objects.create(name="outro")
        self.assertEqual(self.client.get(f"/api/agent/market/surplus-sales/{sale.pk}/", HTTP_X_AGENT_TOKEN="test-agent-token",
                                         HTTP_X_AGENT_NODE_ID=str(other.pk)).status_code, 404)

    def test_a_sale_whose_job_ended_without_closing_no_longer_blocks(self):
        sale = plan_sale(self.ga, for_resource_idx=2, gold_needed=80000)
        Job.objects.filter(pk=sale.job_id).update(status="error")
        self.assertIsNone(plan_sale(self.ga, for_resource_idx=2, gold_needed=80000))   # failed less than an hour ago
        sale.refresh_from_db()
        self.assertEqual(sale.status, "failed")

    def test_the_market_page_shows_the_sale_and_its_story(self):
        sale = plan_sale(self.ga, for_resource_idx=2, gold_needed=80000, purpose="mármore para Porto")
        html = self.client.get(reverse("market:dashboard")).content.decode()
        self.assertIn("Vendendo enxofre de Porto", html)
        self.assertIn("Venda da sobra", html)
        page = self.client.get(reverse("market:dashboard") + "?tab=historico&kind=sobra").context["page"]
        self.assertEqual([e["key"] for e in page], [f"sobra:{sale.pk}"])
        story = home.order_story(f"sobra:{sale.pk}")
        self.assertEqual(story["steps"][0]["title"], "Faltou ouro para comprar")

    def test_the_accounts_tab_edits_the_swap(self):
        url = reverse("accounts:game-account-surplus-swap", args=[self.ga.pk])
        self.assertIn(url, self.client.get(reverse("market:dashboard") + "?tab=contas").content.decode())
        self.client.post(url, {"surplus_swap_pct": "150"})
        self.client.post(url, {"surplus_swap_min_price": "12"})
        self.client.post(url, {"toggle": "1"})
        self.ga.refresh_from_db()
        self.assertEqual((self.ga.surplus_swap_pct, self.ga.surplus_swap_min_price, self.ga.surplus_swap_enabled), (100, 12, False))
