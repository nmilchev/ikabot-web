from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from .models import AgentUpdateRequest, Node
from .rollout import settle


class UpdateSettleTests(TestCase):
    """An update the supervisor never answered does not block the next ones."""

    def setUp(self):
        self.node = Node.objects.create(name="platform-agent-x", agent_version="0.6.30")

    def request(self, version, status="running", minutes=5):
        return AgentUpdateRequest._base_manager.create(
            node=self.node, target_version=version, target_image="repo@sha256:x", status=status,
            started_at=timezone.now() - timedelta(minutes=minutes) if status == "running" else None)

    def test_the_version_the_agent_reports_closes_the_update(self):
        r = self.request("0.6.30", minutes=600)
        self.assertEqual(settle(self.node), (1, 0))
        r.refresh_from_db()
        self.assertEqual(r.status, "succeeded")
        self.assertIsNotNone(r.finished_at)

    def test_an_update_without_answer_is_given_up_after_half_an_hour(self):
        r = self.request("0.6.31", minutes=45)
        settle(self.node)
        r.refresh_from_db()
        self.assertEqual(r.status, "failed")

    def test_a_recent_update_and_a_waiting_one_are_left_alone(self):
        running = self.request("0.6.31", minutes=10)
        queued = self.request("0.6.32", status="queued")
        self.assertEqual(settle(self.node), (0, 0))
        running.refresh_from_db(); queued.refresh_from_db()
        self.assertEqual((running.status, queued.status), ("running", "queued"))
