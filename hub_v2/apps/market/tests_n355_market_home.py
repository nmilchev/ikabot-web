"""N-355: one market page (Agora, Histórico, Ofertas, Balanço, Contas) for buying between the accounts and from other
players; the old addresses open it on their tab, and what an account has available is what it can really spend."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot

from . import home
from .models import InternalMarketOrder, PublicMarketOrder, PublicMarketPurchase


class MarketHomeTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.account = Account.objects.create(node=Node.objects.create(name="agente"), label="Conta",
                                              email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Construtor",
                                             open_for_market=True, open_for_public_market=True,
                                             market_min_gold=200000, market_min_stock=1000)
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={},
                                       base_snapshot={"gold": 900000},
                                       cities=[{"id": 10, "name": "Vila", "wood": 6000, "marble": 500},
                                               {"id": 11, "name": "Porto", "wood": 3000, "marble": 4000}])
        now = timezone.now()
        self.order = PublicMarketOrder.objects.create(
            game_account=self.ga, resource_idx=2, target_city_id=11, target_city_name="Porto", buyer_city_id=10,
            buyer_city_name="Vila", amount_needed=4000, amount_target=8000, amount_bought=3000, gold_spent=30000,
            purpose="Esconderijo Lv 11 em Vila e Porto",
            targets=[{"city_id": 10, "city_name": "Vila", "need": 3000, "purpose": "", "sent": 0},
                     {"city_id": 11, "city_name": "Porto", "need": 1000, "purpose": "", "sent": 0}])
        self.trip = PublicMarketPurchase.objects.create(
            order=self.order, seller_city_id=91, seller_city_name="Lumbridge", seller_player="Soul Split", amount=3000,
            unit_price=10, total_gold=30000, ships=6, bought_at=now - timedelta(minutes=30),
            arrival_at=now + timedelta(minutes=30), charged=False)

    def _page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_menu_is_called_mercado(self):
        page = self._page(reverse("market:dashboard"))
        self.assertIn(">Mercado<", page.replace("\n", "").replace("  ", ""))
        self.assertNotIn("Mercado Interno", page)

    def test_agora_shows_the_trip_with_where_the_ship_is_and_why_it_was_bought(self):
        page = self._page(reverse("market:dashboard"))
        for text in ("Mármore para Vila", "Soul Split", "Lumbridge", "Esconderijo Lv 11 em Vila e Porto", "volta carregado"):
            self.assertIn(text, page)

    def test_trip_halves_out_with_gold_then_back_loaded(self):
        now = timezone.now()
        self.trip.bought_at, self.trip.arrival_at = now - timedelta(minutes=10), now + timedelta(minutes=50)
        out = home.trip_view(self.trip, now)
        self.assertEqual((out["phase"], out["cargo"], out["back"]), ("out", 30000, False))
        self.trip.bought_at, self.trip.arrival_at = now - timedelta(minutes=50), now + timedelta(minutes=10)
        back = home.trip_view(self.trip, now)
        self.assertEqual((back["phase"], back["cargo"], back["back"]), ("back", 3000, True))
        later = home.trip_view(self.trip, now + timedelta(minutes=5))
        self.assertLess(later["pos"], back["pos"])          # coming back: the ship moves toward the buyer's side

    def test_old_addresses_open_their_tab(self):
        self.assertEqual(self.client.get(reverse("market:balance")).context["tab"], "balanco")
        self.assertEqual(self.client.get(reverse("market:public-market")).context["tab"], "ofertas")
        self.assertEqual(self.client.get(reverse("market:dashboard") + "?tab=xyz").context["tab"], "agora")

    def test_every_tab_renders(self):
        for tab in ("agora", "historico", "ofertas", "balanco", "contas"):
            with self.subTest(tab=tab):
                self._page(reverse("market:dashboard") + f"?tab={tab}")

    def test_history_mixes_both_markets_pages_them_and_opens_one_story(self):
        seller = GameAccount.objects.create(account=self.account, lobby_account_id=2, server_id="s78-br",
                                            server_language="br", server_number=78, name="Vendedor")
        for _ in range(home.PAGE_SIZE + 3):
            InternalMarketOrder.objects.create(buyer_node=self.account.node, buyer_account=self.account, buyer_game_account=self.ga, seller_account=self.account,
                                               seller_game_account=seller, resource_idx=0, amount=1000, unit_price=5,
                                               buyer_city_id=10, status="completed")
        response = self.client.get(reverse("market:dashboard") + "?tab=historico")
        page = response.context["page"]
        self.assertEqual(page.paginator.count, home.PAGE_SIZE + 4)
        self.assertEqual(len(page.object_list), home.PAGE_SIZE)
        only_general = self.client.get(reverse("market:dashboard") + "?tab=historico&kind=geral").context["page"]
        self.assertEqual([e["key"] for e in only_general], [f"geral:{self.order.pk}"])
        story = self._page(reverse("market:dashboard") + f"?tab=historico&open=geral:{self.order.pk}")
        for text in ("Pedido pelo plano", "Comprado de Soul Split", "Voltando carregado"):
            self.assertIn(text, story)

    def test_available_gold_leaves_out_what_is_reserved_and_the_gold_reserve(self):
        row = self.client.get(reverse("market:dashboard") + "?tab=contas").context["page"][0]
        self.assertEqual(row["current"], 900000)
        self.assertEqual(row["reserved"], 30000)          # the purchase not charged yet
        self.assertEqual(row["available"], 900000 - 30000 - 200000)

    def test_available_stock_is_above_the_minimum_less_what_is_sold(self):
        other = GameAccount.objects.create(account=self.account, lobby_account_id=3, server_id="s78-br",
                                           server_language="br", server_number=78, name="Comprador")
        InternalMarketOrder.objects.create(buyer_node=self.account.node, buyer_account=self.account, buyer_game_account=other, seller_account=self.account,
                                           seller_game_account=self.ga, resource_idx=0, amount=2000, unit_price=5,
                                           buyer_city_id=1, status="jobs_running")
        row = next(r for r in self.client.get(reverse("market:dashboard") + "?tab=contas").context["page"] if r["ga"] == self.ga)
        stock = {s["idx"]: s for s in row["stock_free"]}
        self.assertEqual(stock[0]["free"], (6000 - 1000) + (3000 - 1000) - 2000)
        self.assertEqual(stock[2]["free"], 0 + (4000 - 1000))

    def test_balance_counts_the_general_market_too(self):
        context = self.client.get(reverse("market:balance") + "?days=0").context
        self.assertEqual(context["public"]["totals"]["gold"], 30000)
        self.assertEqual(context["all_gold"], 30000)
        self.assertIn("Soul Split", self._page(reverse("market:balance") + "?days=0"))

    def test_an_order_that_ended_without_buying_is_encerrada_and_asks_nothing(self):
        self.order.status, self.order.reason, self.order.finished_at = "stopped", "ouro abaixo da reserva", timezone.now()
        self.order.save()
        context = self.client.get(reverse("market:dashboard")).context
        self.assertEqual(context["attention"], [])
        history = self.client.get(reverse("market:dashboard") + "?tab=historico").context["page"]
        self.assertEqual(history[0]["state_label"], "encerrada")

    def test_a_failed_purchase_asks_for_attention(self):
        self.order.status, self.order.reason, self.order.finished_at = "failed", "viagem não confirmada", timezone.now()
        self.order.save()
        self.assertIn("Compra de mármore de Construtor falhou", self._page(reverse("market:dashboard")))

    def test_the_story_follows_the_clock_and_what_is_at_sea_comes_last(self):
        now = timezone.now()
        PublicMarketPurchase.objects.create(
            order=self.order, seller_city_id=92, seller_city_name="Lumbridge", seller_player="Soul Split", amount=2000,
            unit_price=10, total_gold=20000, ships=4, bought_at=now - timedelta(minutes=5), arrival_at=now + timedelta(minutes=55))
        steps = home.order_story(f"geral:{self.order.pk}")["steps"]
        titles = [step["title"] for step in steps]
        self.assertEqual(titles, ["Pedido pelo plano", "Comprado de Soul Split · viagem 1", "Comprado de Soul Split · viagem 2",
                                  "Indo com o ouro · viagem 2", "Voltando carregado · viagem 1"])

    def test_what_was_bought_and_is_still_coming_is_shown_apart_from_what_arrived(self):
        page = self._page(reverse("market:dashboard"))
        self.assertIn("/ 8.000 entregue", page)
        self.assertIn("3.000</b> comprado, a caminho", page)

    def test_an_old_reason_with_only_the_cities_says_what_they_are(self):
        self.order.purpose = "Hades, Ártemis e Afrodite"
        self.order.save()
        self.assertIn("obras em Hades, Ártemis e Afrodite", self._page(reverse("market:dashboard")))

    def test_resolved_leaves_precisa_de_voce_and_shows_in_the_story(self):
        self.order.status, self.order.reason, self.order.finished_at = "failed", "viagem não confirmada", timezone.now()
        self.order.save()
        url = reverse("market:attention-resolve", args=["geral", self.order.pk])
        self.assertIn(url, self._page(reverse("market:dashboard")))
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("market-attention-changed", response["HX-Trigger"])
        self.assertEqual(self.client.get(reverse("market:dashboard")).context["attention"], [])
        steps = home.order_story(f"geral:{self.order.pk}")["steps"]
        self.assertEqual((steps[-1]["title"], steps[-1]["text"]), ("Marcada como resolvida", "rodrigo"))
        self.assertEqual(self.client.post(reverse("market:attention-resolve", args=["outro", self.order.pk])).status_code, 404)

