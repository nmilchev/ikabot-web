import json
from datetime import timedelta
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job
from apps.jobs.services.dispatch import build_payload
from apps.jobs.services.workflows import create_job_with_workflow
from apps.telegram.api.webhook import _create_raid_job
from apps.worldintel import tests_n382
from .models import CombatReport, RaidPolicy, RaidTraining
from .training import RaidTrainingView, record_maintenance, settle


class TestRaidPolicy(TestCase):
    def setUp(self):
        self.node = Node.objects.create(name="Test", transport="https", agent_version="0.7.0")
        self.account = Account.objects.create(node=self.node, label="test", email="t@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=22, name="Atena",
                                            server_id="s78-br", server_language="br", server_number=78)
        self.client.force_login(get_user_model().objects.create_superuser(username="test", password="pw"))
        self.inputs = {"_phase": "check_battle", "target_city_id": "100", "_source_city_id": "50",
                       "_previous_reports": ["1"], "units": {"303": 30, "305": 6},
                       "raid_policy": {"replenish": "all"}}
        self.job = self.create(1008, self.inputs)
        self.report = CombatReport.objects.create(game_account=self.ga, combat_id=42, target_city_id="100",
                                                  finished=True, result="victory", attacker_name="Atena",
                                                  attacker_losses={"303": 8})
        self.loop = {"mode": "maintain", "city_id": "50", "target_garrison": {"303": 30}}

    def create(self, code, inputs):
        return Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=code,
                                  status="running", inputs_json=json.dumps(inputs))

    def test_fleet_settings_do_not_enable_troop_rules(self):
        from .models import RaidFleetPolicy
        url = reverse("combat:raid-settings")
        data = dict(ga=str(self.ga.pk), save_fleet=1, distribution=20, departure=80)
        for bad in ({"distribution": -1}, {"distribution": 100}, {"departure": 0}, {"departure": 101}):
            self.assertEqual(self.client.post(url, {**data, **bad}).status_code, 400)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertFalse(RaidPolicy.objects.filter(game_account=self.ga).exists())
        policy = RaidFleetPolicy.objects.get(game_account=self.ga)
        self.assertEqual((policy.distribution_percent, policy.departure_percent), (20, 80))
        self.assertContains(self.client.get(url), 'name="save_fleet"')
        # N-403: the page's one button writes only the part that changed
        army = {**data, "distribution": 30, "unit_305": 6, "replenish": "all", "shortage": "wait"}
        self.client.post(url, {**army, "save_fleet": 0, "save_army": 0})
        self.assertFalse(RaidPolicy.objects.filter(game_account=self.ga).exists())
        self.client.post(url, {**army, "save_fleet": 0, "save_army": 1})
        self.assertEqual(RaidPolicy.objects.get(game_account=self.ga).units, {"305": 6})
        self.assertEqual(RaidFleetPolicy.objects.get(game_account=self.ga).distribution_percent, 20)
        self.client.post(url, {**army, "save_fleet": 1, "save_army": 1})
        self.assertEqual(RaidFleetPolicy.objects.get(game_account=self.ga).distribution_percent, 30)

    def test_shortage_reloaded_at_dispatch_only_for_automatic_departures(self):
        from apps.jobs.services.dispatch import build_payload
        RaidPolicy.objects.create(game_account=self.ga, units={"305": 6}, shortage="other")
        old = {"units":{"308":35,"305":24},"shortage":"wait","replenish":"all"}
        for phase in (None, "send", "wait_movements", "check_battle"):
            job = self.create(1008, {"_phase":phase,"raid_policy":old})
            dispatched = build_payload(job)["inputs"]["raid_policy"]
            self.assertEqual(dispatched,dict(old,shortage="other") if phase in (None,"send") else old)
        self.assertNotIn("raid_policy",build_payload(self.create(1008,{"units":{"303":5}}))["inputs"])

    def test_settings_and_telegram(self):
        url = reverse("combat:raid-settings")
        self.assertContains(self.client.get(url), "Reposição após combate")
        data = dict(ga=str(self.ga.pk), unit_306=12, unit_308=15, shortage="other", replenish="all")
        self.assertEqual(self.client.post(url, {**data, "unit_306": -1}).status_code, 400)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        ok, pk = _create_raid_job("100", "13", str(self.ga.pk), "50")
        self.assertTrue(ok, pk)
        saved = json.loads(Job.objects.get(pk=pk).inputs_json)
        self.assertEqual(saved["raid_policy"]["units"], {"306": 12, "308": 15})
        manual = create_job_with_workflow(account=self.account, game_account=self.ga, node=self.node,
                                          action_code=1008, inputs={"units": {"303": 1}}, status="queued")
        self.assertNotIn("raid_policy", json.loads(manual.inputs_json))
        self.node.agent_version = "0.6.45"
        self.node.save()
        self.assertFalse(_create_raid_job("100", "13", str(self.ga.pk), "50")[0])

    def test_credit_once_before_and_after_report(self):
        loop = self.create(1005, self.loop)
        self.assertTrue(build_payload(loop)["track_raid_training"])
        for _ in range(2):
            record_maintenance(loop, self.loop, "50", {"303": 3})
            settle(self.job, self.inputs, 42)
        child = Job.objects.get(source_job_id=self.job.pk)
        self.assertEqual(json.loads(child.inputs_json)["units"], {"303": 5})
        child.status = "running"
        child.save()
        multi = dict(mode="maintain", maintain_scope="selected_uniform", city_ids=[50, 51])
        record_maintenance(self.create(1005, multi), multi, "51", {"303": 2})
        request = SimpleNamespace(agent_node_id=self.node.pk, data={"units": {"303": 5}})
        view = RaidTrainingView()
        self.assertEqual(view.post(request, child.pk).data["order"], {"303": 3})
        self.assertEqual(view.post(request, child.pk).data["order"], {})
        self.report.pk = None
        self.report.combat_id = 43
        self.report.save()
        settle(self.job, self.inputs, 43)
        self.assertEqual(RaidTraining.objects.get(reference="combat:43").units, {"303": 8})

    def test_only_confirmed_own_losses(self):
        for changes in [{"finished": False}, {"attacker_name": "Hermes"}, {"target_city_id": "999"},
                        {"attacker_losses": {"303": 40}}, {"attacker_losses": {}}]:
            CombatReport.objects.filter(pk=self.report.pk).update(**changes)
            settle(self.job, self.inputs, 42)
            self.report.save()
        settle(self.job, dict(self.inputs, _previous_reports=["42"]), 42)
        settle(self.job, dict(self.inputs, raid_policy={"replenish": "off"}), 42)
        self.assertFalse(RaidTraining.objects.exists())

    def test_survivors_are_not_a_deficit(self):
        settle(self.job, self.inputs, 42, returning=1200)
        self.job.status = "finished"
        self.job.save()
        loop = self.create(1005, self.loop)
        self.assertEqual(build_payload(loop)["raid_away"], {"50": {"303": 22, "305": 6}})
        RaidTraining.objects.update(returning_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(build_payload(loop)["raid_away"], {})

    def test_maintain_only(self):
        loop = self.create(1005, self.loop)
        loop.status = "scheduled"
        loop.scheduled_for = timezone.now() + timedelta(hours=8)
        loop.save()
        settle(self.job, dict(self.inputs, raid_policy={"replenish": "maintain"}), 42)
        loop.refresh_from_db()
        self.assertLess(loop.scheduled_for, timezone.now() + timedelta(hours=1))
        self.assertFalse(Job.objects.filter(source_job_id=self.job.pk).exists())


class TestReview(TestCase):
    def test_other_city_can_supply_the_whole_force_before_first_departure(self):
        f = tests_n382.RaidSelectionTests("test_page_and_filtered_partial")
        f.setUp()
        f.node.agent_version = "0.12.1"
        f.node.save()
        AccountSnapshot.objects.update(military={"by_city": [
            {"city_id":"55","troops":{"308":1,"305":6}},{"city_id":"44","troops":{"308":50,"305":24}}]})
        RaidPolicy.objects.create(game_account=f.ga,units={"308":35,"305":24},shortage="other")
        self.client.force_login(get_user_model().objects.create_superuser(username="admin", password="pw"))
        data = dict(server_id="s78-br",target=["88:32:42"],pick=f.pick+":55")
        result = self.client.post(reverse("worldintel:raid-review"),data)
        self.assertContains(result,"Pode sair de")
        self.assertNotContains(result,"Bloqueado")
        self.assertFalse(Job.objects.exists())

    def test_preview_and_reallocation(self):
        f = tests_n382.RaidSelectionTests("test_page_and_filtered_partial")
        f.setUp()
        f.node.agent_version = "0.7.0"
        f.node.save()
        AccountSnapshot.objects.update(military={"by_city": [{"city_id": "55", "troops": {"Morteiro": 10}},
                                                              {"city_id": "44", "troops": {"305": 6}}]})
        RaidPolicy.objects.create(game_account=f.ga, units={"305": 6}, replenish="all")
        self.client.force_login(get_user_model().objects.create_superuser(username="admin", password="pw"))
        data = dict(server_id="s78-br", target=["88:32:42", "99:32:42"], pick=f.pick + ":55")
        url = reverse("worldintel:raid-review")
        self.assertContains(self.client.post(url, data), "Morteiro × 2")
        data["origin_99"] = f.pick + ":44"
        self.assertNotContains(self.client.post(url, data), "Bloqueado")
        self.assertFalse(Job.objects.exists())
        self.client.post(reverse("worldintel:target-raid"), {**data, "bulk_confirmed": "1"})
        self.assertEqual(Job.objects.filter(action_code=1008).count(), 2)
