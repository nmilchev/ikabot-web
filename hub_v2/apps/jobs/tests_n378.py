"""N-378: the raids a character has going, so each takes its part of the merchant ships."""
import json

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.jobs.models import Job
from apps.orgs import scope
from apps.orgs.services import default_organization


class RaidShareTests(TestCase):
    def setUp(self):
        self.org = default_organization()
        self.token = scope.activate(self.org)
        self.node = Node.objects.create(name="n378", transport="https", agent_version="0.6.43", agent_last_seen_at=timezone.now())
        self.account = Account.objects.create(node=self.node, label="Lobby", email="t@example.com")
        self.greed = GameAccount.objects.create(account=self.account, name="Greed", lobby_account_id=1,
                                                server_id="s78-br", server_language="br", server_number=78)
        self.other = GameAccount.objects.create(account=self.account, name="Outro", lobby_account_id=2,
                                                server_id="s78-br", server_language="br", server_number=78)

    def tearDown(self):
        scope.deactivate(self.token)

    def raid(self, ga, target, status="scheduled", code=1008):
        return Job.objects.create(account=self.account, game_account=ga, node=self.node, action_code=code,
                                  status=status, inputs_json=json.dumps({"target_city_id": target}))

    def share(self, job):
        headers = {"HTTP_X_AGENT_TOKEN": self.node.new_agent_token, "HTTP_X_AGENT_NODE_ID": str(self.node.pk)}
        return self.client.get(f"/api/agent/jobs/{job.pk}/raid-share/", **headers)

    def test_counts_one_per_target_of_the_character(self):
        asking = self.raid(self.greed, "23967", status="running")
        self.raid(self.greed, "23968")                      # Manitoba, waiting for the blockade
        self.raid(self.greed, "23968", status="queued")     # the same raid's next job
        self.raid(self.greed, "99999", status="finished")   # over
        self.raid(self.other, "11111")                      # another character
        self.raid(self.greed, "22222", code=15)             # not a raid
        r = self.share(asking)
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["raids"], r.json()["targets"]), (2, ["23967", "23968"]))

    def test_alone(self):
        self.assertEqual(self.share(self.raid(self.greed, "23967", status="running")).json()["raids"], 1)


class HeldShipsTests(RaidShareTests):
    """Every job that loads merchant ships asks how many are a raid's part; the Movimentos tab shows the split."""

    def setUp(self):
        super().setUp()
        from apps.game.models import AccountSnapshot
        AccountSnapshot.objects.create(account=self.account, game_account=self.greed, cities=[],
                                       base_snapshot={"max_transporters": 215, "free_transporters": 100, "free_freighters": 0})

    def headers(self):
        return {"HTTP_X_AGENT_TOKEN": self.node.new_agent_token, "HTTP_X_AGENT_NODE_ID": str(self.node.pk)}

    def test_parts_in_port_are_held(self):
        from apps.jobs.services.raid_ships import ship_plan
        plan = ship_plan({"free_freighters": 6, "max_transporters": 210}, [{"target": "95562"}])
        self.assertEqual((plan["reserve"], plan["share"]), (21, 189))
        from apps.jobs.services.raid_ships import held_ships
        varennes = self.raid(self.greed, "23967")
        Job.objects.filter(pk=varennes.pk).update(inputs_json=json.dumps(
            {"target_city_id": "23967", "_phase": "check_battle", "_transporters_sent": 96}))
        manitoba = self.raid(self.greed, "23968")
        self.assertEqual(held_ships(str(self.greed.pk))["held"], 96)            # Manitoba's part, all in port
        self.assertEqual(held_ships(str(self.greed.pk), str(manitoba.pk))["held"], 0)   # it may use its own
        r = self.client.get("/api/agent/ships/held/", {"game_account_id": str(self.greed.pk)}, **self.headers())
        self.assertEqual(r.json()["held"], 96)
        share = self.share(manitoba).json()
        self.assertEqual((share["share"], share["reserve"], share["held_by_others"]), (96, 22, 0))

    def test_nothing_held_without_raids(self):
        r = self.client.get("/api/agent/ships/held/", {"game_account_id": str(self.greed.pk)}, **self.headers())
        self.assertEqual(r.json()["held"], 0)

    def test_the_movements_tab_shows_the_split(self):
        from django.contrib.auth import get_user_model
        from django.core.cache import cache
        cache.clear()
        user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.client.force_login(user)
        self.raid(self.greed, "23967")
        self.raid(self.greed, "23968")
        response = self.client.get("/game/")
        card = next(c for c in response.context["account_cards"] if str(c["game_account_id"]) == str(self.greed.pk))
        rs = card["moves"]["raid_ships"]
        self.assertEqual((rs["kept"], rs["share"], rs["reserve"], len(rs["rows"])), (214, 96, 22, 2))
