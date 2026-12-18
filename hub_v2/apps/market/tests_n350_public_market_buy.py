"""N-350: an account is opened to the general market on the market page, like the internal market (Aberto/Fechado,
highest price per unit), and the agent reads those terms -- with the same gold reserve -- before its construction plans
buy from other players."""

import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job

from .models import PublicMarketOffer, PublicMarketOrder, PublicMarketScan
from .public_buy import uncharged_gold
from .services import buyer_market_gold_position


def _city(cid, name, x, *, bo=False):
    return {"id": cid, "name": name, "x": x, "y": 10,
            "buildings": [{"building": "branchOffice", "position": 4, "level": 10}] if bo else []}


@override_settings(AGENT_TOKEN="test-agent-token", AGENT_ALLOWED_IPS="")
class PublicMarketBuyTermsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.account = Account.objects.create(node=Node.objects.create(name="agente"), label="Conta",
                                              email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Construtor",
                                             open_for_market=True, market_min_gold=200000)

    def _terms(self):
        return self._terms_as(self.account.node)

    def _terms_as(self, node):
        return self.client.get(f"/api/agent/market/public-terms/{self.ga.pk}/", HTTP_X_AGENT_TOKEN="test-agent-token",
                               HTTP_X_AGENT_NODE_ID=str(node.pk))

    def test_closed_by_default(self):
        response = self._terms()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"open": False, "internal_open": True, "max_price": 0, "min_gold": 200000})

    def test_opening_and_the_price_reach_the_agent(self):
        self.client.post(reverse("accounts:game-account-public-market-toggle", args=[self.ga.pk]))
        self.client.post(reverse("accounts:game-account-public-market-price", args=[self.ga.pk]),
                         {"public_market_max_price": "25"})
        self.assertEqual(self._terms().json(), {"open": True, "internal_open": True, "max_price": 25, "min_gold": 200000})
        self.client.post(reverse("accounts:game-account-public-market-toggle", args=[self.ga.pk]))
        self.assertFalse(self._terms().json()["open"])

    def test_only_the_agent_of_the_account_reads_the_terms(self):
        self.assertIn(self.client.get(f"/api/agent/market/public-terms/{self.ga.pk}/").status_code, (401, 403))
        other = Node.objects.create(name="outro")
        self.assertEqual(self._terms_as(other).status_code, 404)

    def test_the_market_page_has_the_general_market_columns(self):
        html = self.client.get(reverse("market:participants-partial")).content.decode()
        self.assertIn("Mercado geral", html)
        self.assertIn(reverse("accounts:game-account-public-market-toggle", args=[self.ga.pk]), html)
        self.assertIn(reverse("accounts:game-account-public-market-price", args=[self.ga.pk]), html)


@override_settings(AGENT_TOKEN="test-agent-token", AGENT_ALLOWED_IPS="")
class PublicMarketOrderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.node = Node.objects.create(name="agente")
        self.account = Account.objects.create(node=self.node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Construtor",
                                             open_for_public_market=True)
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={},
                                       base_snapshot={"gold": 900000},
                                       cities=[_city(10, "Porto", 10, bo=True), _city(11, "Vila", 12), _city(12, "Ilha", 40, bo=True)])
        # another account of the hub (another node), same server: never a seller
        other_account = Account.objects.create(node=Node.objects.create(name="outro"), label="Outra",
                                               email="o@example.com", password_enc="x")
        other = GameAccount.objects.create(account=other_account, lobby_account_id=2, server_id="s78-br",
                                           server_language="br", server_number=78, name="Vizinho")
        AccountSnapshot.objects.create(account=other_account, game_account=other, base_snapshot={}, military={},
                                       cities=[_city(77, "Dele", 1)])

    def _post(self, path, data):
        response = self.client.post(f"/api/agent/market/{path}", data=json.dumps(data), content_type="application/json",
                                HTTP_X_AGENT_TOKEN="test-agent-token", HTTP_X_AGENT_NODE_ID=str(self.node.pk))
        return response

    def _order(self, **extra):
        data = {"game_account_id": str(self.ga.pk), "target_city_id": 11, "resource_idx": 0, "amount_needed": 3000,
                "amount_target": 8000, **extra}
        return self._post("public-orders/create/", data).json()

    def test_offers_of_accounts_registered_in_the_hub_are_left_out(self):
        offers = [{"city_id": 77, "player_name": "x"}, {"city_id": 90, "player_name": "Vizinho"},
                  {"city_id": 91, "player_name": "Estranho"}, {"city_id": 10, "player_name": ""}]
        allowed = self._post("public-offers/allowed/", {"game_account_id": str(self.ga.pk), "offers": offers}).json()
        self.assertEqual(allowed["allowed_city_ids"], [91])

    def test_an_order_creates_the_purchase_job_bought_by_the_nearest_branch_office(self):
        answer = self._order()
        self.assertTrue(answer["ok"] and answer["created"])
        order = PublicMarketOrder.objects.get()
        self.assertEqual((order.buyer_city_id, order.target_city_id, order.amount_target), (10, 11, 8000))
        job = Job.objects.get(action_code=812)
        inputs = json.loads(job.inputs_json)
        self.assertEqual((inputs["public_order_id"], inputs["buyer_city_id"], inputs["amount_total"]), (str(order.pk), 10, 8000))
        again = self._order()
        self.assertEqual((again["created"], again["order_id"]), (False, str(order.pk)))   # one at a time
        self.assertEqual(Job.objects.filter(action_code=812).count(), 1)

    def test_closed_account_gets_no_order(self):
        GameAccount.objects.filter(pk=self.ga.pk).update(open_for_public_market=False)
        self.assertEqual(self._order(), {"ok": False, "error": "closed"})

    def test_a_stopped_order_waits_an_hour(self):
        order_id = self._order()["order_id"]
        self._post(f"public-orders/{order_id}/finish/", {"status": "stopped", "reason": "sem oferta"})
        self.assertEqual(self._order(), {"ok": False, "error": "cooldown", "detail": "sem oferta"})

    def test_trips_count_and_the_snapshot_gold_follows_the_game(self):
        order_id = self._order()["order_id"]
        trip = self._post(f"public-orders/{order_id}/purchase/", {
            "seller_city_id": 91, "seller_city_name": "Longe", "seller_player": "Estranho", "amount": 2000,
            "unit_price": 8, "ships": 4, "gold_before": 900000, "gold_after": 884000, "arrival_seconds": 1800}).json()
        self.assertTrue(trip["charged"])
        self.assertEqual(AccountSnapshot.objects.get(game_account=self.ga).base_snapshot["gold"], 884000)
        self._post(f"public-orders/{order_id}/purchases/{trip['purchase_id']}/", {"status": "delivered", "forwarded": True})
        order = PublicMarketOrder.objects.get()
        self.assertEqual((order.amount_bought, order.amount_delivered, order.gold_spent), (2000, 2000, 16000))
        self.assertEqual(order.purchases.get().forwarded, True)
        self._post(f"public-orders/{order_id}/finish/", {"status": "done", "reason": "ok"})
        self.assertEqual(PublicMarketOrder.objects.get().status, "done")

    def test_gold_the_game_has_not_taken_stays_reserved_until_the_trip_arrives(self):
        order_id = self._order()["order_id"]
        trip = self._post(f"public-orders/{order_id}/purchase/", {
            "seller_city_id": 91, "amount": 1000, "unit_price": 10, "gold_before": 900000, "gold_after": 900000}).json()
        self.assertFalse(trip["charged"])
        self.assertEqual(uncharged_gold(self.ga), 10000)
        self.assertEqual(buyer_market_gold_position(self.ga)["reserved"], 10000)
        self._post(f"public-orders/{order_id}/purchases/{trip['purchase_id']}/", {"status": "delivered"})
        self.assertEqual(uncharged_gold(self.ga), 0)

    def test_another_node_cannot_touch_the_order(self):
        order_id = self._order()["order_id"]
        other = Node.objects.create(name="intruso")
        response = self.client.post(f"/api/agent/market/public-orders/{order_id}/finish/", data=json.dumps({"status": "done"}),
                                    content_type="application/json", HTTP_X_AGENT_TOKEN="test-agent-token",
                                    HTTP_X_AGENT_NODE_ID=str(other.pk))
        self.assertEqual(response.status_code, 404)

    def test_a_purchase_read_updates_only_its_resource_on_the_general_market_page(self):
        def scan(offers, **extra):
            return self._post("public-scan/", {"game_account_id": str(self.ga.pk), "scans": [
                {"city_id": 10, "city_name": "Porto", "kind": "full", "offers": offers, **extra}]})

        offer = {"city_id": 91, "amount": 100, "unit_price": 9, "offer_type": 444}
        scan([{**offer, "resource_idx": 0}, {**offer, "resource_idx": 2}])
        scan([{**offer, "resource_idx": 0, "unit_price": 7}], resources=[0])
        rows = sorted(PublicMarketOffer.objects.values_list("resource_idx", "unit_price"))
        self.assertEqual(rows, [(0, 7), (2, 9)])
        self.assertEqual(PublicMarketScan.objects.count(), 1)

    def test_the_orders_show_on_the_plan_and_on_the_general_market_page(self):
        plan = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=1002,
                                  inputs_json=json.dumps({"construction_plan_json": []}), status="scheduled")
        order_id = self._order(source_job_id=str(plan.pk))["order_id"]
        self._post(f"public-orders/{order_id}/purchase/", {"seller_city_id": 91, "seller_player": "Estranho",
                                                          "amount": 2000, "unit_price": 8, "ships": 4})
        page = self.client.get(reverse("market:dashboard")).content.decode()     # N-355: the trips are on Mercado > Agora
        self.assertIn("Mercado geral", page)
        self.assertIn("Estranho", page)
        detail = self.client.get(reverse("jobs:job-detail", args=[plan.pk])).content.decode()
        self.assertIn("Compras no mercado geral", detail)

    # ---- N-354 -------------------------------------------------------------------------------------------------
    def _get(self, path):
        return self.client.get(f"/api/agent/market/{path}", HTTP_X_AGENT_TOKEN="test-agent-token",
                               HTTP_X_AGENT_NODE_ID=str(self.node.pk))

    def test_cities_of_the_same_branch_office_join_one_purchase(self):
        first = self._order(purpose="Esconderijo Lv 11")                        # Vila lacks 3.000 -> 8.000
        joined = self._order(target_city_id=10, amount_needed=1000, amount_target=6000, purpose="Esconderijo Lv 11")
        self.assertEqual((joined["created"], joined["joined"], joined["order_id"]), (False, True, first["order_id"]))
        order = PublicMarketOrder.objects.get()
        self.assertEqual((order.amount_needed, order.amount_target), (4000, 8000))     # 4.000 fit in the 8.000
        self.assertEqual(order.purpose, "Esconderijo Lv 11 em Vila e Porto")
        self._order(amount_needed=9000)                                          # Vila now lacks 9.000
        order.refresh_from_db()
        self.assertEqual((order.amount_needed, order.amount_target), (10000, 10000))   # the order grows
        self.assertEqual(Job.objects.filter(action_code=812).count(), 1)

    def test_another_branch_office_makes_another_purchase(self):
        self._order()
        other = self._order(target_city_id=12, amount_needed=2000, amount_target=5000)  # Ilha buys at its own
        self.assertTrue(other["created"])
        self.assertEqual(sorted(PublicMarketOrder.objects.values_list("buyer_city_id", flat=True)), [10, 12])

    def test_the_job_reads_the_order_and_what_each_city_was_sent(self):
        order_id = self._order(purpose="Muro Lv 3")["order_id"]
        trip = self._post(f"public-orders/{order_id}/purchase/", {"seller_city_id": 91, "amount": 3000, "unit_price": 8}).json()
        self._post(f"public-orders/{order_id}/purchases/{trip['purchase_id']}/",
                   {"status": "delivered", "forwarded_to": {"11": 3000}})
        state = self._get(f"public-orders/{order_id}/").json()
        self.assertEqual((state["status"], state["amount_target"], state["amount_bought"], state["amount_delivered"]),
                         ("open", 8000, 3000, 3000))
        self.assertEqual([(t["city_id"], t["need"], t["sent"]) for t in state["targets"]], [(11, 3000, 3000)])
        self.assertEqual(state["purpose"], "Muro Lv 3 em Vila")

    def test_buying_trips_are_not_shown_as_combat(self):
        from apps.combat.services.outgoing import outgoing

        AccountSnapshot.objects.filter(game_account=self.ga).update(movements={"movement_details": [
            {"mission": "trade", "is_own": True, "origin": {"name": "Porto"}, "target": {"name": "Longe"}},
            {"mission": "plunder", "is_own": True, "origin": {"name": "Porto"}, "target": {"name": "Alvo"}},
        ]})
        self.assertEqual([m["target"] for m in outgoing()["others"]], ["Alvo"])

    def test_no_order_while_the_gold_is_inside_the_reserve_but_an_open_one_can_still_be_joined(self):
        opened = self._order()                                   # gold 900.000, no reserve: opens
        self.assertTrue(opened["created"])
        GameAccount.objects.filter(pk=self.ga.pk).update(market_min_gold=5_000_000)
        joined = self._order(target_city_id=12, resource_idx=0)   # Ilha has its own Branch Office: would be a new order
        self.assertEqual((joined["ok"], joined["error"]), (False, "no_gold"))
        self.assertIn("dentro da Res. Ouro de 5.000.000", joined["detail"])
        self.assertTrue(self._order(target_city_id=11, resource_idx=0)["ok"])   # same Branch Office as the open one
        self.assertEqual(PublicMarketOrder.objects.count(), 1)

