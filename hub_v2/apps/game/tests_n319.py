"""N-319: the game panel's templates stay balanced (a stray </div> closed the panel early and broke its
layout and indicators), and the panel cache is per person and per organization."""
import re
from pathlib import Path

from django.test import SimpleTestCase

from apps.game.services.dashboard_cache import get_dashboard_cache_key

TEMPLATES = Path(__file__).resolve().parent / "templates" / "game"


class PanelTemplatesBalancedTests(SimpleTestCase):
    def test_divs_and_templates_open_and_close_in_pairs(self):
        files = [TEMPLATES / "dashboard.html", *sorted((TEMPLATES / "partials").glob("*.html"))]
        for path in files:
            text = re.sub(r"\{#.*?#\}|<script[\s>].*?</script>", "", path.read_text(encoding="utf-8"), flags=re.S)
            with self.subTest(template=path.name):
                self.assertEqual(len(re.findall(r"<div[\s>]", text)), text.count("</div>"), "div")
                self.assertEqual(len(re.findall(r"<template[\s>]", text)), text.count("</template>"), "template")


class PanelCacheKeyTests(SimpleTestCase):
    def test_each_organization_has_its_own_panel(self):
        self.assertNotEqual(get_dashboard_cache_key(1, "a"), get_dashboard_cache_key(1, "b"))
        self.assertNotEqual(get_dashboard_cache_key(1, "a"), get_dashboard_cache_key(2, "a"))
        self.assertEqual(get_dashboard_cache_key(1, None), get_dashboard_cache_key(1))
