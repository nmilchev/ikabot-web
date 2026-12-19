"""N-169: the world map — its summary (targets by state, ring, first reading day, why cities were read again) and the
pages that serve it."""
import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.espionage.models import SpyReport
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job

from .models import WorldDump, WorldDumpCity, WorldDumpIsland
from .services.world_map import build_summary, island_detail, search_islands

OK = "Missão completada com sucesso!"
FAILED = "Missão falhada!"
RICH = {"wood": 150000, "wine": 90000}
POOR = {"wood": 1000}


class WorldMapTests(TestCase):
    def setUp(self):
        cache.clear()
        self.node = Node.objects.create(name="agente", transport="https")
        self.account = Account.objects.create(node=self.node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Atenas")
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga,
                                       cities=[{"id": 100, "x": 50, "y": 50}])
        self.dump = WorldDump.objects.create(account=self.account, game_account=self.ga, status="complete",
                                             captured_at=timezone.now())
        near = WorldDumpIsland.objects.create(dump=self.dump, island_id="1", x=52, y=50, resource_type=1, city_count=3)
        far = WorldDumpIsland.objects.create(dump=self.dump, island_id="2", x=50, y=62, resource_type=3, city_count=1)
        for pos, (cid, state, owner) in enumerate([("11", "inactive", "Alvo"), ("12", "inactive", "Rico"),
                                                   ("13", "", "Ativo")]):
            WorldDumpCity.objects.create(dump=self.dump, island=near, position=pos, game_city_id=cid, type="city",
                                         state=state, owner_name=owner, ally_tag="ABC" if owner == "Ativo" else "")
        WorldDumpCity.objects.create(dump=self.dump, island=near, position=5, type="buildplace")
        WorldDumpCity.objects.create(dump=self.dump, island=far, position=0, game_city_id="21", type="city",
                                     state="inactive", owner_name="Longe")
        self.root = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=16,
                                       status="scheduled", inputs_json=json.dumps({"city_ids": "ga:100"}), timeout_sec=60)
        Job.objects.filter(pk=self.root.pk).update(created_at=timezone.now() - timedelta(days=10))
        self.root.refresh_from_db()
        self.spy = Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=15,
                                      status="finished", inputs_json="{}", timeout_sec=60, root_job_id=self.root.pk)
        self.n = 0

    def _report(self, city, days_ago, status=OK, data=POOR, valid_days=30):
        self.n += 1
        at = timezone.now() - timedelta(days=days_ago)
        report = SpyReport.objects.create(game_account=self.ga, report_id=str(self.n),
                                          target_city_id=city, mission_id=5, result_status=status, data_json=data,
                                          created_by_job=self.spy, expires_at=at + timedelta(days=valid_days))
        SpyReport.objects.filter(pk=report.pk).update(created_at=at)

    def test_summary_counts_targets_ring_first_day_and_why_read_again(self):
        self._report("11", 9, status=FAILED)
        self._report("11", 8)                          # again because the first failed
        self._report("12", 9, data=RICH, valid_days=4)  # rich: 4 days
        self._report("12", 3, data=RICH, valid_days=4)  # read again after it expired
        Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=15, status="running",
                           inputs_json=json.dumps({"target_city_id": "21"}), timeout_sec=60, root_job_id=self.root.pk)

        summary = build_summary(self.dump, self.root)

        rows = {row[0]: row for row in summary["islands"]}
        near, far = rows["1"], rows["2"]
        self.assertEqual(near[7:13], [2, 2, 0, 0, 0, 1])   # 2 targets, both valid, one of them rich
        self.assertEqual(far[7:13], [1, 0, 0, 1, 1, 0])    # never read, being spied now
        self.assertEqual((near[13], far[13]), (0, 2))      # rings of 5: distance 2 and 12
        self.assertEqual(near[14], [1, 2])                 # first good readings: day 1 and day 2 of the campaign
        totals = {k: sum(day[k] for day in summary["rereads"]) for k in summary["rereads"][0]}
        self.assertEqual(totals, {"new": 1, "failed": 1, "old_rule": 0, "rich": 1, "poor": 0, "early": 0})
        self.assertEqual(summary["houses"], [[50, 50, 1]])
        self.assertEqual(len(summary["days"]), 11)

    def test_summary_splits_targets_by_alliance(self):
        WorldDumpCity.objects.filter(dump=self.dump, game_city_id="12").update(ally_tag="-CA-", owner_id="7")
        WorldDumpCity.objects.filter(dump=self.dump, game_city_id="11").update(owner_id="8")
        self._report("11", 1)
        self._report("12", 1, data=RICH)

        rows = {row[0]: row for row in build_summary(self.dump, self.root, history=False)["islands"]}

        near, far = rows["1"], rows["2"]
        self.assertEqual(near[7:13], [2, 2, 0, 0, 0, 1])
        # t v e n r rich stock of the -CA- target only, so the map can leave the alliance out
        self.assertEqual(near[16]["-CA-"][:6], [1, 1, 0, 0, 0, 1])
        self.assertEqual(list(near[16]), ["-CA-"])         # targets without an alliance are not listed
        self.assertEqual(far[16], 0)
        # per player too, with the alliance, so a player of a left-out alliance is not taken twice
        owners = {name: row for name, row in near[17].items()}
        self.assertEqual(sorted(r[0] for r in owners.values()), ["", "-CA-"])
        self.assertEqual(sum(r[1] for r in owners.values()), 2)

    def test_my_alliance_comes_from_the_current_embassy_too(self):
        from .services import atlas

        # in the collection my city has no alliance yet (joined later); another player of the alliance is on "2"
        WorldDumpCity.objects.create(dump=self.dump, island=WorldDumpIsland.objects.get(dump=self.dump, island_id="2"),
                                     position=3, game_city_id="100", type="city", owner_name="Eu")
        WorldDumpCity.objects.filter(dump=self.dump, game_city_id="21").update(ally_tag="-CA-")
        self.assertEqual(atlas.index(self.dump, None)["allies"], [])
        AccountSnapshot.objects.filter(game_account=self.ga).update(base_snapshot={"embassy": {"tag": "-CA-"}})

        result = atlas.index(self.dump, None)

        self.assertIn("-CA-", result["tags"])
        far = WorldDumpIsland.objects.get(dump=self.dump, island_id="2").pk
        self.assertEqual((result["mine"], result["allies"]), ([far], [far]))

    def test_all_characters_use_the_organizations_newest_campaign(self):
        from .services.world_map import current_campaign_root

        other = GameAccount.objects.create(account=self.account, lobby_account_id=2, server_id="s78-br",
                                           server_language="br", server_number=78, name="Carcereiro")
        dump_owner = GameAccount.objects.create(account=self.account, lobby_account_id=3, server_id="s78-br",
                                                server_language="br", server_number=78, name="Coletor")
        newer = Job.objects.create(account=self.account, game_account=other, node=self.node, action_code=16,
                                   status="scheduled", inputs_json="{}", timeout_sec=60)

        self.assertIsNone(current_campaign_root(dump_owner))               # the collecting character has none
        found = current_campaign_root(server_id="s78-br", organization_id=self.account.organization_id)
        self.assertEqual(found.pk, newer.pk)
        self.assertIsNone(current_campaign_root(server_id="s99-br", organization_id=self.account.organization_id))

    def test_leave_out_suggestions(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        WorldDumpCity.objects.filter(dump=self.dump, game_city_id="12").update(ally_tag="-CA-", owner_id="7")
        WorldDumpCity.objects.filter(dump=self.dump, game_city_id="11").update(owner_id="8")
        user = get_user_model().objects.create_superuser("chefe", "chefe@example.com", "x")
        self.client.force_login(user)
        url = reverse("worldintel:atlas-exclude") + f"?dump={self.dump.pk}"

        html = self.client.get(url + "&q=ca").content.decode()
        self.assertIn('data-excl="tag" data-value="-CA-"', html)
        self.assertNotIn("ABC", html)                       # an alliance without targets is not offered
        html = self.client.get(url + "&q=alv").content.decode()
        self.assertIn('data-excl="player" data-value="8"', html)
        self.assertNotIn("Ativo", self.client.get(url + "&q=ativo").content.decode())   # not a target
        self.assertEqual(self.client.get(url + "&q=").content.decode().strip(), "")

    def test_island_detail_and_search(self):
        self._report("11", 9, status=FAILED)
        self._report("11", 8)
        detail = island_detail(self.dump, "1")
        self.assertEqual(detail["free"], 1)
        city = detail["cities"][0]
        self.assertEqual((city["read"], city["reads"], city["history"][1]["why"]), ("valid", 2, "anterior falhou"))
        self.assertEqual(detail["cities"][1]["read"], "never")
        self.assertEqual(search_islands(self.dump, "abc"), ["1"])
        self.assertEqual(search_islands(self.dump, "lon"), ["2"])

    def test_expired_rich_stock_is_only_historical(self):
        self._report("11", 3, data=RICH, valid_days=1)
        self._report("12", 1, data=POOR)
        summary = build_summary(self.dump, self.root)
        near = next(item for item in summary["islands"] if item[0] == "1")
        self.assertEqual((near[12], near[15]), (0, 1000))
        quick = build_summary(self.dump, self.root, history=False)
        self.assertEqual(quick["days"], [])
        self.assertEqual(next(row for row in quick["islands"] if row[0] == "1")[15], 1000)
        detail = island_detail(self.dump, "1")
        self.assertEqual(detail["valid_stock"], 1000)
        self.assertEqual(detail["rich_count"], 0)
        self.assertIn(("wood", "Madeira", 150000), detail["cities"][0]["resources"])

    def test_pages(self):
        user = get_user_model().objects.create_user(username="rodrigo", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(user)
        page = self.client.get("/intel/map/")
        if page.status_code == 404:                       # the app may be mounted elsewhere
            from django.urls import reverse
            page = self.client.get(reverse("worldintel:map"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "wm-canvas")
        from django.urls import reverse
        data = self.client.get(reverse("worldintel:map-data") + f"?dump={self.dump.pk}").json()
        self.assertEqual(len(data["islands"]), 2)
        island = self.client.get(reverse("worldintel:map-island") + f"?dump={self.dump.pk}&island=1")
        self.assertContains(island, "Alvo")
        report = self.client.get(reverse("worldintel:map-island"), {"dump": self.dump.pk, "island": 1, "report": 1})
        self.assertContains(report, "Estoque válido")
        self.assertContains(report, "Alvo")
        found = self.client.get(reverse("worldintel:map-search") + f"?dump={self.dump.pk}&q=Rico").json()
        self.assertEqual(found["islands"], ["1"])
