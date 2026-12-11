"""N-332: the Manter efetivo form shows the citizens a target consumes, with the costs the agent read in the game."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.jobs.views.create import _training_form_context


class TrainingFormCitizensTests(SimpleTestCase):
    def _context(self, base):
        snapshot = SimpleNamespace(base_snapshot=base, military={"by_city": []})
        cities = [{"id": 98010, "name": "Savana", "free_citizens": 11, "buildings": [{"building": "barracks", "position": 3}]}]
        return _training_form_context(snapshot, cities)

    def test_citizens_come_from_the_costs_read_in_the_game(self):
        ctx = self._context({"unit_costs_troops": {"read_at": 1, "units": {"303": {"citizens": 1, "wood": 20}}}})
        catalog = {u["id"]: u for u in ctx["unit_catalog"]}
        self.assertEqual(catalog[303]["citizens"], 1)
        self.assertIsNone(catalog[305]["citizens"])       # not read yet: nothing shown instead of a guess
        hoplite = next(u for u in ctx["troops_units"] if u["id"] == 303)
        self.assertEqual(hoplite["citizens"], 1)
        self.assertEqual(ctx["training_cities"][0]["free_citizens"], 11)

    def test_without_a_reading_no_citizens(self):
        ctx = self._context({})
        self.assertTrue(all(u["citizens"] is None for u in ctx["unit_catalog"]))
