"""N-306: the score KPI of the game panel — the game's total, its parts and its history."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountHistoryMetric, AccountSnapshot, AccountSnapshotHistory
from apps.game.services.dashboard_cache import bump_dashboard_cache_version
from apps.game.services.kpi_history import build_history_map, fill_score, score_parts


def _score(total, building, research, army, place):
    return {"player_score": {"total": total, "building": building, "research": research, "army": army, "place": place}}


class ScorePartsTests(TestCase):
    def test_the_parts_of_a_reading(self):
        self.assertEqual(score_parts(_score(1000, 800, 150, 20, 42)),
                         {"score": 1000, "score_building": 800, "score_research": 150, "score_army": 20, "score_place": 42})
        self.assertEqual(score_parts({}), {})
        self.assertEqual(score_parts({"player_score": {"total": 0}}), {})

    def test_points_without_a_reading_keep_the_known_one(self):
        series = [{"gold": 1}, {"gold": 2, "score": 10, "score_place": 5}, {"gold": 3}, {"gold": 4, "score": 12}]
        fill_score(series)
        self.assertEqual([point["score"] for point in series], [10, 10, 10, 12])
        self.assertEqual(series[0]["score_place"], 5)
        untouched = [{"gold": 1}]
        self.assertEqual(fill_score(untouched), [{"gold": 1}])


class ScoreHistoryTests(TestCase):
    def setUp(self):
        bump_dashboard_cache_version()
        self.now = timezone.now().replace(minute=0, second=0, microsecond=0)
        node = Node.objects.create(name="node-score")
        self.account = Account.objects.create(node=node, label="Lobby", email="s@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Jogador")

    def test_the_history_carries_the_score_and_old_compacted_points_do_not_drop_to_zero(self):
        AccountHistoryMetric.objects.create(id="11111111-1111-1111-1111-111111111111", account=self.account, game_account=self.ga,
                                            captured_at=self.now - timedelta(hours=30), metrics={"gold": 5, "income": 0, "cities": 1, "resources": 0, "troops": 0, "ships": 0})
        AccountSnapshotHistory.objects.create(account=self.account, game_account=self.ga, captured_at=self.now - timedelta(hours=10),
                                              base_snapshot={"gold": 5, **_score(1000, 800, 150, 20, 42)}, cities=[{}], military={})
        AccountSnapshotHistory.objects.create(account=self.account, game_account=self.ga, captured_at=self.now - timedelta(hours=2),
                                              base_snapshot={"gold": 5, **_score(1100, 880, 160, 20, 40)}, cities=[{}], military={})
        series = build_history_map([str(self.ga.pk)], "24h", now=self.now)[str(self.ga.pk)]
        self.assertEqual(series[0]["score"], 1000)                 # before the first reading: the first known one
        self.assertEqual(series[-1]["score"], 1100)
        self.assertEqual(series[-1]["score_building"], 880)
        self.assertEqual(series[-1]["score_place"], 40)


class ScoreKpiTests(TestCase):
    def setUp(self):
        cache.clear()
        user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(user)
        node = Node.objects.create(name="agente", transport="https")
        account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        for number, base in ((1, _score(1000, 800, 150, 20, 42)), (2, _score(500, 400, 60, 10, 90)), (3, {})):
            ga = GameAccount.objects.create(account=account, lobby_account_id=number, server_id=f"s{number}-br",
                                            server_language="br", server_number=number, name=f"Jogador {number}")
            AccountSnapshot.objects.create(account=account, game_account=ga, military={}, base_snapshot=base, cities=[])

    def test_the_panel_has_the_score_card_and_its_window(self):
        response = self.client.get("/game/")
        self.assertEqual(response.context["kpi"]["score"], 1500)            # the account not read yet adds nothing
        html = response.content.decode()
        self.assertIn("kpiModal='score'", html)
        self.assertIn('id="score-history-chart"', html)
        self.assertIn('data-score="1000"', html)
        self.assertIn('data-score-building="800"', html)
        self.assertIn('data-score-place="42"', html)
        self.assertIn('data-score="0"', html)
