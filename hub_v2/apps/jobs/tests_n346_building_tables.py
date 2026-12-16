"""N-346: the buildings' table kept in the hub comes first, a broken or missing copy falls back to ika-tools, and the
option in Configurações switches the copy off."""
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.jobs.management.commands.update_building_tables import table_differences
from apps.jobs.services import building_tables, construction_preview
from apps.settings_app.utils import set_setting

REQUIRED = sorted(set(construction_preview.BUILDING_TO_IKA_TOOLS.values()))
LIVE = {"from": "ika-tools"}


def _rows(n):
    return [{"level": i, "wood": i * 10, "building_time": "1m"} for i in range(1, n + 1)]


class BuildingTablesTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "edificios.json"
        patcher = mock.patch.object(building_tables, "TABLE_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)
        building_tables._cache.update(mtime=None, tables=None)
        fetch = mock.patch.object(construction_preview, "fetch_ika_tools_tables", return_value=LIVE)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def write(self, tables):
        self.path.write_text(json.dumps({"levels": {k: len(v) for k, v in tables.items()}, "tables": tables}), encoding="utf-8")

    def test_the_kept_table_comes_first(self):
        tables = {name: _rows(5) for name in REQUIRED}
        self.write(tables)
        self.assertEqual(construction_preview.get_ika_tools_tables(), tables)
        self.fetch.assert_not_called()

    def test_a_broken_copy_is_refused_and_ika_tools_is_used(self):
        tables = {name: _rows(5) for name in REQUIRED}
        tables[REQUIRED[0]] = [{"level": 1}, {"level": 3}]                      # a level skipped
        self.write(tables)
        with self.assertLogs("apps.jobs.services.building_tables", "WARNING"):
            self.assertEqual(construction_preview.get_ika_tools_tables(), LIVE)

    def test_a_copy_missing_a_building_is_refused(self):
        self.write({name: _rows(5) for name in REQUIRED[1:]})
        self.assertEqual(construction_preview.get_ika_tools_tables(), LIVE)

    def test_without_the_file_ika_tools_is_used_and_nothing_is_logged(self):
        with self.assertNoLogs("apps.jobs.services.building_tables", "WARNING"):
            self.assertEqual(construction_preview.get_ika_tools_tables(), LIVE)

    def test_the_option_off_ignores_the_copy(self):
        self.write({name: _rows(5) for name in REQUIRED})
        set_setting(building_tables.SETTING_KEY, "0")
        self.assertEqual(construction_preview.get_ika_tools_tables(), LIVE)

    def test_the_differences_show_lost_and_changed_levels(self):
        lost, changes = table_differences({"a": _rows(3)}, {"a": _rows(2) + [{"level": 3, "wood": 1}], "b": _rows(1)})
        self.assertEqual(lost, [])
        self.assertEqual(len(changes), 2)                                       # a level 3 changed, b level 1 new
        lost, _ = table_differences({"a": _rows(3)}, {"a": _rows(2)})
        self.assertEqual(lost, ["a: 1 nível(is) sumiram"])

    def test_the_settings_card_switches_the_option(self):
        self.client.force_login(get_user_model().objects.create_user("rodrigo", password="x", is_staff=True, is_superuser=True))
        self.assertIn("Tabela de edifícios", self.client.get("/settings/").content.decode())
        self.client.post("/settings/building-tables/toggle/", {"enabled": "0"})
        self.assertFalse(building_tables.local_tables_enabled())
        self.client.post("/settings/building-tables/toggle/", {"enabled": "1"})
        self.assertTrue(building_tables.local_tables_enabled())


class ShippedFileTests(TestCase):
    def test_the_file_in_the_repository_is_complete(self):
        data = json.loads(building_tables.TABLE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(building_tables.table_problems(data["tables"], REQUIRED, data["levels"]), [])
