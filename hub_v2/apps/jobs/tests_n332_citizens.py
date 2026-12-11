"""N-332: the Manter efetivo form shows the citizens a target consumes, with the costs the agent read in the game."""
import json
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.models import Job
from apps.jobs.views.create import _training_form_context
from apps.jobs.views.jobs import JobListView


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


class JobDetailPopulationTests(TestCase):
    """N-332: the Manter efetivo table on the job page shows the citizens of what is missing and of the whole target,
    and a full status reading does not wipe the costs the training job read."""

    def setUp(self):
        user = get_user_model().objects.create_user("rodrigo", password="x", is_staff=True)
        self.user = user
        node = Node.objects.create(name="agente", transport="https")
        self.account = Account.objects.create(node=node, label="Conta", email="c@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s78-br",
                                             server_language="br", server_number=78, name="Jogador")
        self.snapshot = AccountSnapshot.objects.create(
            account=self.account, game_account=self.ga,
            cities=[{"id": 1, "name": "Duma", "free_citizens": 200}, {"id": 2, "name": "Savana", "free_citizens": 12}],
            military={"by_city": [{"city_id": 1, "troops": {"Hoplita": 50}}, {"city_id": 2, "troops": {}}]},
            base_snapshot={"unit_costs_troops": {"read_at": 1, "units": {"303": {"citizens": 1}, "305": {"citizens": 5}}}})

    def _display(self):
        job = Job(action_code=1005, game_account=self.ga, account=self.account, inputs_json=json.dumps({
            "building_type": "troops", "mode": "maintain", "maintain_scope": "selected_uniform",
            "city_ids": ["1", "2"], "target_garrison": {"303": 50, "305": 6}}))
        return JobListView._train_display(job)

    def test_citizens_of_what_is_missing_and_population_of_the_target(self):
        display = self._display()
        rows = {r["name"]: r for r in display["maintain_rows"]}
        self.assertEqual((rows["Hoplita"]["citizens"], rows["Hoplita"]["population"]), (50, 100))
        self.assertEqual((rows["Morteiro"]["citizens"], rows["Morteiro"]["population"]), (60, 60))
        self.assertEqual(display["maintain_totals"]["citizens"], 110)
        self.assertEqual(display["maintain_totals"]["population"], 160)
        self.assertEqual(display["free_citizens"], 212)
        self.assertTrue(display["citizens_known"])

    def test_without_costs_read_nothing_is_guessed(self):
        self.snapshot.base_snapshot = {}
        self.snapshot.save()
        display = self._display()
        self.assertFalse(display["citizens_known"])
        self.assertTrue(all(r["citizens"] is None for r in display["maintain_rows"]))

    def test_a_full_status_keeps_the_unit_costs(self):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from apps.game.api.agent import UpdateSnapshotView
        request = APIRequestFactory().post("/api/agent/snapshots", {
            "game_account_id": str(self.ga.pk), "base_snapshot": {"gold": 5},
            "cities": self.snapshot.cities, "military": self.snapshot.military}, format="json")
        force_authenticate(request, user=self.user)
        UpdateSnapshotView.as_view(authentication_classes=[], permission_classes=[])(request)
        self.snapshot.refresh_from_db()
        self.assertEqual(self.snapshot.base_snapshot["gold"], 5)
        self.assertEqual(self.snapshot.base_snapshot["unit_costs_troops"]["units"]["303"]["citizens"], 1)
