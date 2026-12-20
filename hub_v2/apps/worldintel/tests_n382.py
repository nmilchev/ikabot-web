from datetime import timedelta
from unittest.mock import patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.espionage.models import SpyReport
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job, JobLog

from .models import WorldDump, WorldDumpCity, WorldDumpIsland
from .services.targets import raid_targets
from .views import WorldTargetRaidView


class RaidSelectionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.node = Node.objects.create(name="Agente", transport="https")
        self.account = Account.objects.create(node=self.node, label="A", email="a@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, name="A",
                                             server_id="s78-br", server_number=78, server_language="br")
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, cities=[
            {"id": 44, "x": 1, "y": 1, "name": "Longe"}, {"id": 55, "x": 49, "y": 50, "name": "Perto"}])
        dump = WorldDump.objects.create(account=self.account, game_account=self.ga, captured_at=timezone.now())
        island = WorldDumpIsland.objects.create(dump=dump, island_id="32", x=50, y=50)
        for cid in ("88", "99"):
            WorldDumpCity.objects.create(dump=dump, island=island, game_city_id=cid, owner_name="Teste", type="city")
            SpyReport.objects.create(game_account=self.ga, report_id=cid, target_city_id=cid, target_owner="Teste",
                                     target_owner_id="42", target_x=50, target_y=50, mission_id=5, result_status="sucesso",
                                     data_json={"wood": 500000}, expires_at=timezone.now()+timedelta(days=1))
        self.pick = str(self.ga.pk)

    def rows(self):
        return raid_targets(self.account.organization, "s78-br", min_total=1)["targets"]

    def submit(self, boosted=False, **data):
        request = RequestFactory().post("/", {"server_id": "s78-br", "back": "who=player:42&who=tag:AA&min=5&page=2",
                                               "bulk_confirmed": "1", "target": ["88:32:42", "99:32:42", "88:32:42"], **data})
        if boosted:
            request.META["HTTP_HX_REQUEST"] = "true"
        request.organization = self.account.organization
        request.session = {}
        request._messages = FallbackStorage(request)
        return WorldTargetRaidView().post(request)

    @patch("apps.telegram.api.webhook._create_raid_job", return_value=(True, "ok"))
    def test_manual_and_filters(self, create):
        self.assertEqual(self.rows()[0]["accounts"][0]["city_id"], "55")
        response = self.submit(pick=[self.pick, self.pick], **{"src_"+self.pick: "44"})
        self.assertEqual(create.call_count, 2)
        self.assertEqual({c.args[0] for c in create.call_args_list}, {"88", "99"})
        self.assertTrue(all(c.kwargs["source_city_id"] == "44" for c in create.call_args_list))
        self.assertURLEqual(response.url, reverse("worldintel:targets")+"?view=raid&who=player:42&who=tag:AA&min=5&page=2")

    @patch("apps.telegram.api.webhook._create_raid_job", return_value=(True, "ok"))
    def test_nearest_and_card(self, create):
        self.submit(pick=self.pick)
        self.assertEqual(create.call_args.kwargs["source_city_id"], "55")
        self.submit(target=[], city_id="88", island_id="32", owner_id="42", pick=self.pick+":44")
        self.assertEqual(create.call_args.kwargs["source_city_id"], "44")

    @patch("apps.espionage.api.views._choose_raid_account")
    @patch("apps.telegram.api.webhook._create_raid_job")
    def test_invalid_selection_never_falls_back(self, create, choose):
        self.submit(pick="invalid")
        self.submit(pick=self.pick+":123")
        self.submit(target=["88:31:42", "99:32:19", "123:32:42"])
        choose.assert_not_called()
        create.assert_not_called()

    def test_dispatch_after_stock_read(self):
        job = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=1008,
                                 status="running", inputs_json='{"target_city_id":"88"}')
        def state():
            return next(t["state"] for t in self.rows() if t["city_id"] == "88")
        self.assertEqual(state(), "raiding")
        job.status = "error"
        job.save()
        self.assertEqual(state(), "new")
        JobLog.objects.create(job=job, message="[Raid] Exército enviado. Verificando batalha")
        self.assertEqual(state(), "raided")
        SpyReport.objects.filter(report_id="88").update(created_at=timezone.now()+timedelta(seconds=1))
        self.assertEqual(state(), "new")


    @patch("apps.telegram.api.webhook._create_raid_job", return_value=(True, "ok"))
    @patch("apps.espionage.api.views._choose_raid_account")
    @patch("apps.espionage.api.views._parse_enemy_intel", return_value={})
    def test_automatic_partial_result(self, parse, choose, create):
        choose.side_effect = [[], [{"ga_id": self.pick, "source_city_id": "44", "source_city_name": "Longe",
                                    "ga_name": "A"}]]
        self.submit()
        create.assert_called_once_with("99", "32", self.pick, source_city_id="44")

    def test_page_and_filtered_partial(self):
        from django.contrib.auth import get_user_model

        self.client.force_login(get_user_model().objects.create_superuser(username="admin", password="pw"))
        url = reverse("worldintel:targets")
        params = {"min": "100000", "who": ["player:42", "tag:AA"], "view": "raid"}
        response = self.client.get(url, params)
        self.assertContains(response, 'id="tgBulk"')
        self.assertContains(response, 'class="tg-sel"', count=2)
        self.assertContains(response, "who=player%3A42&amp;who=tag%3AAA")
        Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=1008,
                           status="running", inputs_json='{"target_city_id":"88"}')
        cache.clear()
        response = self.client.get(url, {**params, "hide_raided": "1"}, HTTP_HX_TARGET="tg-list")
        self.assertContains(response, 'class="tg-sel"', count=1)
        self.assertContains(response, 'hide_raided=1')
        self.assertNotContains(response, 'id="tgBulk"')


    @patch("apps.telegram.api.webhook._create_raid_job", return_value=(True, "ok"))
    def test_origin_override_only_replaces_one_target(self, create):
        self.submit(pick=self.pick+":44", origin_99=self.pick+":55")
        self.assertEqual([(c.args[0], c.kwargs["source_city_id"]) for c in create.call_args_list],
                         [("88", "44"), ("99", "55")])
        create.reset_mock()
        self.submit(pick=self.pick+":44", origin_99=self.pick+":999")
        create.assert_called_once_with("88", "32", self.pick, source_city_id="44")

    @patch("apps.telegram.api.webhook._create_raid_job")
    def test_review_cannot_dispatch(self, create):
        self.submit(pick=self.pick, bulk_confirmed="")
        self.submit(pick=self.pick, boosted=True)
        create.assert_not_called()
