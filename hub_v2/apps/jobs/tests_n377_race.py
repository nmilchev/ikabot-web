"""N-377: two reschedules of the same workflow at the same instant must not end a job in error (19/12)."""
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import Account, Node
from apps.jobs.models import Workflow, WorkflowRun
from apps.jobs.services import workflows
from apps.orgs import scope
from apps.orgs.services import default_organization


class WorkflowRunSequenceTests(TestCase):
    def setUp(self):
        self.token = scope.activate(default_organization())
        self.node = Node.objects.create(name="n377r", transport="https", agent_version="0.6.38", agent_last_seen_at=timezone.now())
        self.account = Account.objects.create(node=self.node, label="L", email="r@example.com")
        self.workflow = Workflow.objects.create(account=self.account, node=self.node, workflow_type="test", status="running")

    def tearDown(self):
        scope.deactivate(self.token)

    def test_a_number_taken_meanwhile_is_skipped(self):
        workflows.create_workflow_run(workflow=self.workflow, status="queued")
        real = workflows._next_run_sequence
        calls = []

        def stale(workflow):      # the first read happened before the other reschedule saved its run
            calls.append(1)
            return 1 if len(calls) == 1 else real(workflow)

        with patch.object(workflows, "_next_run_sequence", side_effect=stale):
            run = workflows.create_workflow_run(workflow=self.workflow, status="queued")

        self.assertEqual(run.sequence, 2)
        self.assertEqual(sorted(WorkflowRun.objects.filter(workflow=self.workflow).values_list("sequence", flat=True)), [1, 2])
