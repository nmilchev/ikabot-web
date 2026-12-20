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
        self.assertEqual(r.json(), {"raids": 2, "targets": ["23967", "23968"]})

    def test_alone(self):
        self.assertEqual(self.share(self.raid(self.greed, "23967", status="running")).json()["raids"], 1)
