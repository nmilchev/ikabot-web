"""N-334: one click closes every missing IP sharing pair of a world."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, GameAccount, Node
from apps.diplomacy import sharing
from apps.diplomacy.models import IPSharingPairResult, IPSharingSnapshot
from apps.jobs.models import Job
from apps.orgs import scope
from apps.orgs.models import Membership
from apps.orgs.services import default_organization

IP = "203.0.113.7"


class CloseAllTests(TestCase):
    def setUp(self):
        self.org = default_organization()
        self.token = scope.activate(self.org)
        self.node = Node.objects.create(name="close", transport="https", agent_version="0.6.10", agent_last_seen_at=timezone.now())
        self.key = self.node.new_agent_token
        self.account = Account.objects.create(node=self.node, label="Lobby", email="close@example.com")
        self.a, self.b, self.c = (self.character(name, i) for i, name in enumerate(("Alpha", "Beta", "Gamma"), 1))
        for ga in (self.a, self.b, self.c):
            self.snapshot(ga)
        self.user = get_user_model().objects.create_user("owner-n334", password="x")
        Membership.objects.filter(user=self.user).update(role="owner", organization=self.org)

    def tearDown(self):
        scope.deactivate(self.token)

    def character(self, name, identifier):
        return GameAccount.objects.create(account=self.account, name=name, lobby_account_id=identifier,
                                          server_id="s78-br", server_language="br", server_number=78)

    def snapshot(self, ga, peers=None):
        IPSharingSnapshot.objects.update_or_create(game_account=ga, defaults={"peers": peers or [], "exit_ip": IP,
            "checked_at": timezone.now(), "source_node_id": ga.account.node_id})

    def peer(self, ga, state):
        return {"name": ga.name, "player_id": str(ga.lobby_account_id), "state": state}

    def test_one_job_takes_every_missing_pair_of_the_world(self):
        self.snapshot(self.a, [self.peer(self.b, "active")])
        self.snapshot(self.b, [self.peer(self.a, "active")])
        created, skipped = sharing.close("s78-br", self.user)
        self.assertEqual((created, skipped), (2, []))
        job = Job.objects.get(action_code=32)
        inputs = json.loads(job.inputs_json)
        self.assertEqual(inputs["mode"], "close")
        self.assertEqual({frozenset(p) for p in inputs["pairs"]},
                         {frozenset((str(self.a.pk), str(self.c.pk))), frozenset((str(self.b.pk), str(self.c.pk)))})
        self.assertEqual({a["id"] for a in inputs["accounts"]}, {str(self.a.pk), str(self.b.pk), str(self.c.pk)})

    def test_accounts_held_by_the_close_job_wait(self):
        sharing.close("s78-br", self.user)
        with self.assertRaises(ValueError):
            sharing.close("s78-br", self.user)
        for ga in (self.a, self.b, self.c):          # neither reads nor single operations run alongside it
            with self.assertRaises(ValueError):
                sharing.queue(ga.pk, "read")
        self.assertEqual(sharing.request_sync(list(sharing.accounts()), None, force=True), 0)
        self.assertEqual(Job.objects.filter(action_code=32).count(), 1)

    def test_single_operations_of_the_same_login_run_one_at_a_time(self):
        sharing.queue(self.a.pk, "invite", self.b.pk)
        with self.assertRaisesMessage(ValueError, "deste login"):
            sharing.queue(self.c.pk, "invite", self.a.pk)

    def test_nothing_missing_or_old_agent_is_explained(self):
        self.node.agent_version = "0.6.9"
        self.node.save(update_fields=["agent_version"])
        with self.assertRaisesMessage(ValueError, "o agente precisa ser atualizado"):
            sharing.close("s78-br", self.user)
        with self.assertRaisesMessage(ValueError, "Não há acordos faltando"):
            sharing.close("s99-br", self.user)
        self.assertFalse(Job.objects.filter(action_code=32).exists())

    def test_agent_result_of_each_pair_survives_the_job_and_shows_on_the_row(self):
        response = self.client.post("/api/agent/diplomacy/ip-sharing/", {
            "game_account_id": str(self.a.pk), "peers": [], "exit_ip": IP,
            "outcomes": [{"peer_game_account_id": str(self.b.pk), "ok": False, "message": "o pedido não apareceu do outro lado"},
                         {"peer_game_account_id": str(self.a.pk), "ok": False, "message": "self"}],
        }, content_type="application/json", HTTP_X_AGENT_TOKEN=self.key, HTTP_X_AGENT_NODE_ID=str(self.node.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(IPSharingPairResult.objects.count(), 1)
        Job.objects.all().delete()
        self.client.force_login(self.user)
        page = self.client.get("/diplomacy/ip-sharing/")
        self.assertContains(page, "Não fechou: o pedido não apareceu do outro lado")
        self.assertContains(page, "3 acordos faltando")
        self.assertContains(page, 'data-mode="close"')

    def test_same_proxy_keeps_the_pair_after_the_ip_reading_expires(self):
        IPSharingSnapshot.objects.update(checked_at=timezone.now() - timezone.timedelta(minutes=20))
        self.assertEqual(sharing.closable(sharing.pairs(list(sharing.accounts()))), [])   # agent in common only
        self.node.proxy = "http://proxy.example:8000"
        self.node.save(update_fields=["proxy"])
        self.assertEqual(len(sharing.closable(sharing.pairs(list(sharing.accounts())))), 3)

    def test_page_button_queues_the_close(self):
        self.client.force_login(self.user)
        response = self.client.post("/diplomacy/ip-sharing/", {"mode": "close", "server": "s78-br"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Fechando 3 acordos", response["HX-Trigger"])
        self.assertContains(response, "Fechando")
