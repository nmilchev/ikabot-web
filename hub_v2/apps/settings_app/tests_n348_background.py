"""N-348: backup, optimisation and the usage collection run in a process of their own (a thread died with the
recycled web process), slow windows of the usage collection shrink, and incomplete backups are listed and removed
only when asked."""
import os
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError
from django.test import TestCase
from django.urls import reverse

from apps.jobs.models import JobLog
from . import background, maintenance, usage


class MaintenanceProcessTests(TestCase):
    def setUp(self):
        cache.clear()
        self.dir = tempfile.mkdtemp()
        patcher = patch.object(maintenance, "BACKUP_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def file(self, name, size=10):
        with open(os.path.join(self.dir, name), "wb") as out:
            out.write(b"x" * size)

    def test_start_hands_the_run_to_a_process_and_the_process_closes_it(self):
        with patch.object(maintenance, "_launch") as launch:
            self.assertTrue(maintenance.start("backup"))
        kind, run_id = launch.call_args.args
        self.assertEqual((kind, maintenance.last_run("backup")["status"]), ("backup", "running"))
        self.assertTrue(maintenance.busy())
        with patch.object(maintenance, "_backup", lambda: ("feito", 5, "ok")):
            call_command("hub_task", "maintenance", kind, run_id)
        run = maintenance.last_run("backup")
        self.assertEqual((run["id"], run["status"], run["detail"]), (run_id, "ok", "feito"))
        self.assertFalse(maintenance.busy())

    def test_a_process_that_cannot_start_leaves_the_run_failed_and_the_lock_free(self):
        with patch.object(maintenance, "_launch", side_effect=OSError("no fork")), self.assertRaises(OSError):
            maintenance.start("optimize")
        self.assertEqual(maintenance.last_run("optimize")["status"], "failed")
        self.assertFalse(maintenance.busy())

    def test_the_process_is_detached_from_the_web_process(self):
        with patch.object(background.subprocess, "Popen") as popen:
            background.launch("maintenance", "backup", "backup-1")
        command = popen.call_args.args[0]
        self.assertEqual(command[-4:], ["hub_task", "maintenance", "backup", "backup-1"])
        self.assertTrue(command[1].endswith("manage.py"))
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_incomplete_backups_are_listed_and_removed_only_when_asked(self):
        self.file("ikabot_hub_20261208_0400.sql.gz")
        self.file("ikabot_hub_20261209_0400.sql.gz.partial", 30)
        self.file("ikabot_hub_20261210_0400.sql.gz.partial", 12)
        self.file("other.partial")
        self.assertEqual([p["name"] for p in maintenance.partial_backups()],
                         ["ikabot_hub_20261210_0400.sql.gz.partial", "ikabot_hub_20261209_0400.sql.gz.partial"])
        cache.add(maintenance.RUNNER_LOCK, "backup", 60)             # a backup writing its own .partial
        self.assertEqual(maintenance.partial_backups(), [])
        self.assertIsNone(maintenance.remove_partial_backups())
        cache.clear()
        self.assertEqual(maintenance.remove_partial_backups(), (2, 42))
        self.assertEqual(sorted(os.listdir(self.dir)), ["ikabot_hub_20261208_0400.sql.gz", "other.partial"])
        self.assertFalse(maintenance.busy())

    def test_the_page_shows_them_and_the_button_removes_them(self):
        self.file("ikabot_hub_20261209_0400.sql.gz.partial", 30)
        self.client.force_login(get_user_model().objects.create_user("n348-staff", is_staff=True))
        page = self.client.get(reverse("settings_app:maintenance"))
        self.assertContains(page, "Apagar incompletos")
        self.client.post(reverse("settings_app:maintenance"), {"action": "remove_partials"})
        self.assertEqual(os.listdir(self.dir), [])
        self.assertNotContains(self.client.get(reverse("settings_app:maintenance")), "Apagar incompletos")


class UsageProcessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_the_collection_runs_in_the_process_and_frees_the_lock(self):
        with patch.object(usage, "_launch") as launch:
            self.assertTrue(usage.start())
            self.assertFalse(usage.start())
        token = launch.call_args.args[0]
        with patch.object(usage, "collect") as collect:
            call_command("hub_task", "usage", token)
        collect.assert_called_once()
        self.assertFalse(usage.collecting())

    def test_a_failed_collection_says_so_and_frees_the_lock(self):
        with patch.object(usage, "_launch") as launch:
            usage.start()
        with patch.object(usage, "collect", side_effect=RuntimeError("boom")), self.assertLogs("apps.settings_app.usage", "ERROR"):
            usage.execute(launch.call_args.args[0])
        self.assertFalse(usage.collecting())
        self.assertIn("interrompida", cache.get(usage.ERROR_KEY))

    @patch.object(usage, "BATCH_SIZE", 100)
    @patch.object(usage, "MIN_BATCH_SIZE", 2)
    def test_a_slow_window_is_read_again_in_smaller_pieces(self):
        from apps.accounts.models import Account, Node
        from apps.jobs.models import Job
        from apps.orgs.models import Organization

        org = Organization.objects.create(name="N348", slug="n348")
        node = Node.objects.create(name="n348", organization=org, transport="https")
        account = Account.objects.create(node=node, organization=org, label="A", email="a@example.com", password_enc="x")
        job = Job.objects.create(account=account, node=node, action_code=1)
        for i in range(30):
            JobLog.objects.create(job=job, message="m" * i)
        original = usage._aggregate_query
        expected = original(JobLog, "job__account__organization_id")
        windows = []

        def query(model, anchor, bounds=None):
            rows = model._base_manager.filter(pk__gte=bounds[0], pk__lte=bounds[1]).count()
            windows.append(rows)
            if rows > 10:
                raise OperationalError(1969, "statement deadline exceeded")
            return original(model, anchor, bounds)

        with patch.object(usage, "_aggregate_query", side_effect=query):
            actual = usage._aggregate(JobLog, "job__account__organization_id")
        self.assertEqual(sorted(map(tuple, expected)), sorted(map(tuple, actual)))
        self.assertEqual(windows[:3], [30, 25, 6])                         # 100 -> 25 -> 6 rows asked
        self.assertTrue(all(w <= 6 for w in windows[3:]))
