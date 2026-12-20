"""N-343: the raid carries the wall the hub knows (last combat, else the city's level) and the garrison report used
(date and link); the spy list opens filtered by the target city; the job log shows that link."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.combat.models import BattleIntel
from apps.espionage.models import SpyReport
from apps.jobs.models import Job
from apps.jobs.services.log_format import format_log
from apps.telegram.api.webhook import _create_raid_job
from apps.worldintel.models import WorldDump, WorldDumpCity, WorldDumpIsland


class RaidIntelTests(TestCase):
    def setUp(self):
        node = Node.objects.create(name="agente", transport="https")
        account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Greed")
        dump = WorldDump.objects.create(account=account, game_account=self.ga, captured_at=timezone.now())
        island = WorldDumpIsland.objects.create(dump=dump, island_id="1482", name="Ilha", x=50, y=50)
        WorldDumpCity.objects.create(dump=dump, island=island, type="city", state="inactive", game_city_id="10677",
                                     owner_id="9", owner_name="Shicoriver", name="shiquéria", level=27)

    def raid_inputs(self) -> dict:
        ok, msg = _create_raid_job("10677", "1482", str(self.ga.pk), source_city_id="98025")
        self.assertTrue(ok, msg)
        import json
        raw = Job.objects.filter(action_code=1008).latest("created_at").inputs_json
        return raw if isinstance(raw, dict) else json.loads(raw)

    def garrison(self, data):
        return SpyReport.objects.create(game_account=self.ga, report_id="g1", target_city_id="10677",
                                        target_city_name="shiquéria", target_owner="Shicoriver", mission_id=6,
                                        result_status="Sucesso", data_json=data)

    def test_without_a_combat_the_wall_is_estimated_by_the_city_level(self):
        inputs = self.raid_inputs()
        self.assertEqual(inputs["wall_level"], 21)                         # 80% of 27, never the old fixed 15
        self.assertEqual(inputs["wall_source"], "estimada pela cidade nível 27")
        self.assertNotIn("garrison_report", inputs)                        # never spied: "desconhecida"

    def test_a_combat_there_gives_the_real_wall(self):
        BattleIntel.objects.create(server_id="s78-br", kind="wall", key="10677", value_json={"level": 9})
        inputs = self.raid_inputs()
        self.assertEqual((inputs["wall_level"], inputs["wall_source"]), (9, "último combate na cidade"))

    def test_an_empty_garrison_report_goes_with_its_date_and_link(self):
        report = self.garrison({"quartel": "Hoplita", "tropas_em_shiqueria": "Nenhuma unidade disponível."})
        garrison = self.raid_inputs()["garrison_report"]
        self.assertTrue(garrison["empty"])
        self.assertEqual(garrison["date"], timezone.localtime(report.created_at).strftime("%d/%m/%Y"))
        self.assertEqual(garrison["url"], "/espionage/?target_city=10677&mission_id=6")

    def test_a_garrison_with_troops_is_not_empty(self):
        self.garrison({"troops_data": [{"category": "Terrestres", "units": [{"name": "Hoplita", "count": 40}]}]})
        inputs = self.raid_inputs()
        self.assertFalse(inputs["garrison_report"]["empty"])
        self.assertEqual(inputs["enemy_units"], {"303": 40})

    def test_the_link_opens_the_spy_list_of_that_city(self):
        self.garrison({})
        SpyReport.objects.create(game_account=self.ga, report_id="other", target_city_id="555", target_city_name="Outra",
                                 mission_id=6, result_status="Sucesso", data_json={})
        self.client.force_login(get_user_model().objects.create_user("rodrigo", password="x", is_staff=True))
        page = self.client.get("/espionage/?target_city=10677&mission_id=6").content.decode()
        self.assertIn("shiquéria", page)
        self.assertNotIn("Outra", page)

    def test_the_log_line_shows_the_link_as_a_field(self):
        line = format_log("warn", "[Raid] Guarnição vazia, espionada em 07/11/2026, muralha 21 (estimada pela cidade "
                                  "nível 27). Usando lote mínimo (siege+frente): {305: 6, 303: 30}"
                                  " - /espionage/?target_city=10677&mission_id=6")
        self.assertNotIn("/espionage/", line["title"])
        link = [f for f in line["fields"] if f["href"]]
        self.assertEqual(link[0]["href"], "/espionage/?target_city=10677&mission_id=6")


class DisabledAccountRaidTests(TestCase):
    """20/12: the alert suggested characters whose lobby account was disabled."""

    def setUp(self):
        RaidIntelTests.setUp(self)

    def test_the_raid_button_refuses_a_disabled_lobby_account(self):
        Account.objects.filter(pk=self.ga.account_id).update(active=False)
        ok, msg = _create_raid_job("10677", "1482", str(self.ga.pk), source_city_id="98025")
        self.assertFalse(ok)
        self.assertIn("desativada", msg)
        self.assertFalse(Job.objects.filter(action_code=1008).exists())

    def test_the_suggestion_leaves_out_blocked_and_disabled_characters(self):
        from apps.espionage.api.views import _choose_raid_account, _stale_game_accounts

        GameAccount.objects.filter(pk=self.ga.pk).update(blocked=True)
        self.assertEqual(_stale_game_accounts("s78-br"), [])
        self.assertEqual(_choose_raid_account("10677", "9", "s78-br"), [])

    def test_the_targets_page_offers_only_enabled_characters(self):
        from apps.game.models import AccountSnapshot
        from apps.worldintel.services.targets import _own_cities

        AccountSnapshot.objects.create(game_account=self.ga, account=self.ga.account,
                                       cities=[{"id": 98025, "name": "Casa", "x": 50, "y": 51}])
        org = self.ga.account.organization
        self.assertEqual(len(_own_cities(org, "s78-br")), 1)
        Account.objects.filter(pk=self.ga.account_id).update(active=False)
        self.assertEqual(_own_cities(org, "s78-br"), [])
