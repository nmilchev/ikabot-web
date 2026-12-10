"""N-321: an action that already exists for the character -- the same, a new city, alike, replace, presets."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.jobs.models import Job
from apps.jobs.services import duplicates
from apps.jobs.services.workflows import create_job_with_workflow

LOOP = 1006
ALERT = 701


class Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser("n321", "n321@example.com", "x")
        self.client.force_login(self.user)
        node = Node.objects.create(name="node-321")
        self.account = Account.objects.create(node=node, label="lobby", email="l@example.com", password_enc="enc")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s1-br",
                                             server_language="br", server_number=1, name="Lord Kretos")

    def make(self, code, inputs):
        return create_job_with_workflow(account=self.account, game_account=self.ga, node=self.account.node,
                                        action_code=code, inputs=inputs, status="scheduled")

    def loop(self, city, dtype="wood", **extra):
        return {"city_id": city, "donation_type": dtype, "donation_method": "2", "method_value": 50,
                "interval_minutes": 1440, "random_wait_minutes": 60, **extra}

    def submit(self, code, data, decision=None):
        post = {"game_account": str(self.ga.pk), "action_code": str(code), **data}
        if decision:
            post["dup_decision"] = decision
        return self.client.post("/jobs/new/submit/", post, HTTP_HX_REQUEST="true")

    def active(self, code):
        return Job.objects.filter(game_account=self.ga, action_code=code, status__in=duplicates.ACTIVE_STATUSES)


class ConfigTests(Base):
    def test_what_a_loop_writes_while_it_runs_does_not_count(self):
        running = self.loop("10", carry_over_amount=500, free_left_seen=177749)
        self.assertEqual(duplicates.config_of(LOOP, running), duplicates.config_of(LOOP, self.loop("10")))

    def test_an_empty_field_is_its_default_and_numbers_are_numbers(self):
        self.assertEqual(duplicates.config_of(LOOP, {"city_id": "10", "donation_type": "wood"}),
                         duplicates.config_of(LOOP, self.loop("10")))
        self.assertEqual(duplicates.config_of(LOOP, self.loop("10", method_value="50")),
                         duplicates.config_of(LOOP, self.loop("10")))

    def test_same_alike_and_other_cities(self):
        self.make(LOOP, self.loop("10"))
        self.assertTrue(duplicates.check(self.ga, LOOP, self.loop("10")).same)
        alike = duplicates.check(self.ga, LOOP, self.loop("10", method_value=80))
        self.assertFalse(alike.same)
        self.assertTrue(alike.alike)
        other = duplicates.check(self.ga, LOOP, self.loop("11"))
        self.assertFalse(other.same or other.alike)

    def test_where_the_city_is_a_setting_another_city_is_alike(self):
        login = {"city": "10", "collect_favor": True}
        self.make(6, login)
        found = duplicates.check(self.ga, 6, {**login, "city": "11"})
        self.assertFalse(found.same)
        self.assertTrue(found.alike)
        diffs = duplicates.differences(6, {**login, "city": "11"}, login, {"10": "Atenas", "11": "Esparta"})
        self.assertEqual([(d["old"], d["new"]) for d in diffs], [("Atenas", "Esparta")])

    def test_an_action_without_city_is_alike_with_any_other_configuration(self):
        self.make(ALERT, {"interval_minutes": 10})
        self.assertTrue(duplicates.check(self.ga, ALERT, {"interval_minutes": 10}).same)
        self.assertTrue(duplicates.check(self.ga, ALERT, {"interval_minutes": 30}).alike)


class FormTests(Base):
    def test_a_repeat_is_asked_before_anything_is_made(self):
        self.make(ALERT, {"interval_minutes": 10, "min_troops": 1, "min_fleet": 1})
        page = self.submit(ALERT, {"interval_minutes": "10", "min_troops": "1", "min_fleet": "1"}).content.decode()
        self.assertIn("Já existe", page)
        self.assertIn('name="dup_decision"', page)
        self.assertEqual(self.active(ALERT).count(), 1)

    def test_replace_cancels_the_old_one_and_makes_the_new(self):
        old = self.make(ALERT, {"interval_minutes": 10, "min_troops": 1, "min_fleet": 1})
        self.submit(ALERT, {"interval_minutes": "10", "min_troops": "1", "min_fleet": "1"}, decision="replace")
        old.refresh_from_db()
        self.assertEqual(old.status, "cancelled")
        self.assertEqual(self.active(ALERT).count(), 1)

    def test_create_anyway_makes_a_second(self):
        self.make(ALERT, {"interval_minutes": 10, "min_troops": 1, "min_fleet": 1})
        self.submit(ALERT, {"interval_minutes": "10", "min_troops": "1", "min_fleet": "1"}, decision="all")
        self.assertEqual(self.active(ALERT).count(), 2)

    def test_nothing_alike_is_made_straight_away(self):
        self.submit(ALERT, {"interval_minutes": "10", "min_troops": "1", "min_fleet": "1"})
        self.assertEqual(self.active(ALERT).count(), 1)


class GuardTests(Base):
    """The per-city path: all cities again after founding a new one -- only the new city is made."""

    def test_only_the_new_city(self):
        from apps.jobs.views.create import JobSubmitView, _DUP_GUARD, _DuplicateGuard

        for city in ("10", "11"):
            self.make(LOOP, self.loop(city))
        guard = _DuplicateGuard("apply", "new_only")
        token = _DUP_GUARD.set(guard)
        try:
            made = sum(JobSubmitView._create_single_job(self.ga, LOOP, self.loop(city)) for city in ("10", "11", "12"))
        finally:
            _DUP_GUARD.reset(token)
        self.assertEqual(made, 1)
        self.assertEqual(guard.skipped, 2)
        cities = sorted(json.loads(j.inputs_json)["city_id"] for j in self.active(LOOP))
        self.assertEqual(cities, ["10", "11", "12"])

    def test_planning_makes_nothing(self):
        from apps.jobs.views.create import JobSubmitView, _DUP_GUARD, _DuplicateGuard

        plan = _DuplicateGuard("plan")
        token = _DUP_GUARD.set(plan)
        try:
            JobSubmitView._create_single_job(self.ga, LOOP, self.loop("10"))
        finally:
            _DUP_GUARD.reset(token)
        self.assertEqual(len(plan.planned), 1)
        self.assertFalse(self.active(LOOP).exists())


class PresetTests(Base):
    def test_a_preset_skips_the_same_and_counts_the_alike(self):
        from apps.profiles.services import _already_there

        self.make(LOOP, self.loop("10"))
        report = {}
        self.assertTrue(_already_there(self.ga, LOOP, self.loop("10"), report))
        self.assertFalse(_already_there(self.ga, LOOP, self.loop("10", method_value=80), report))
        self.assertFalse(_already_there(self.ga, LOOP, self.loop("12"), report))
        self.assertEqual(report, {"skipped": 1, "alike": 1})


class PresetCityTests(Base):
    def test_a_city_picked_by_the_preset_is_the_same_job_where_the_city_is_a_setting(self):
        from apps.profiles.services import _already_there

        self.make(30, {"city_id": "10", "interval_minutes": 60, "notify_telegram": True})
        report = {}
        self.assertTrue(_already_there(self.ga, 30, {"city_id": "11", "interval_minutes": 60, "notify_telegram": True}, report))
        self.assertFalse(_already_there(self.ga, 30, {"city_id": "11", "interval_minutes": 60, "notify_telegram": True}, report,
                                        city_picked=False))
        self.assertEqual(report, {"skipped": 1, "alike": 1})

    def test_per_city_actions_still_count_the_city(self):
        self.make(LOOP, self.loop("10"))
        self.assertFalse(duplicates.check(self.ga, LOOP, self.loop("11"), city_picked=True).same)


class ResultStaysOnThePageTests(Base):
    def test_running_a_preset_from_htmx_answers_204_with_the_result_as_toasts(self):
        from django.urls import reverse
        from apps.profiles.models import Preset

        preset = Preset.objects.create(name="Mensagens")
        resp = self.client.post(reverse("profiles:preset-execute", args=[preset.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 204)
        self.assertIn("hubMessages", resp.get("HX-Trigger", ""))

    def test_a_boosted_full_page_keeps_its_notices(self):
        from django.contrib import messages
        from django.http import HttpResponse
        from django.test import RequestFactory
        from core.middleware import HtmxBoostMiddleware

        page = ('<html><body><div id="page-content"><p>oi</p></div>'
                '<div data-toast="3 j&#x27;existiam" data-toast-type="info" data-toast-duration="9000" class="hidden"></div></body></html>')
        request = RequestFactory().get("/x", HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
        resp = HtmxBoostMiddleware(lambda r: HttpResponse(page)).process_response(request, HttpResponse(page))
        self.assertEqual(resp.content.decode(), "<p>oi</p>")
        trigger = json.loads(resp["HX-Trigger"])
        self.assertEqual(trigger["hubMessages"]["items"], [{"type": "info", "message": "3 j'existiam", "duration": 9000}])
