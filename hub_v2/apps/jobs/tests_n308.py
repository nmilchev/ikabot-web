"""N-308: the construction plan preview shows what the other cities can send and what is really missing."""
from unittest import mock

from django.template.loader import render_to_string
from django.test import TestCase

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.models import ConstructionResourceReservation, Job
from apps.jobs.services import construction_preview as cp


def _rows(last):
    return [{"level": level, "wood": 1000 * level, "marble": 0, "wine": 0, "glas": 0, "sulfur": 0,
             "building_time": "1m"} for level in range(1, last + 1)]


def _city(cid, name, wood=0, wine=0, wine_use=0, tradegood=2):
    return {"id": cid, "name": name, "wood": wood, "wine": wine, "marble": 0, "crystal": 0, "sulfur": 0,
            "tradegood": tradegood, "wine_consumption": wine_use, "resource_production_per_hour": 500,
            "tradegood_production_per_hour": 300, "buildings": [{"building": "optician", "level": 31, "position": 7}]}


class ExternalSupplyTests(TestCase):
    def setUp(self):
        node = Node.objects.create(name="node-n308")
        self.node = node
        self.account = Account.objects.create(node=node, label="Lobby", email="l@example.com", password_enc="x")
        self.ga = GameAccount.objects.create(account=self.account, lobby_account_id=1, server_id="s1-br",
                                             server_language="br", server_number=1, name="Monarca",
                                             market_min_stock=500_000)
        AccountSnapshot.objects.create(account=self.account, game_account=self.ga, military={}, base_snapshot={}, cities=[
            _city("1", "Pobre", wood=1_000),                    # in the plan, short of wood
            _city("2", "Rica", wood=200_000),                   # in the plan too, spends less than it has
            _city("3", "Fora", wood=80_000),                    # not in the plan; another job holds part of it
            _city("4", "Vinhedo", wine=60_000, wine_use=200, tradegood=1),
        ])
        other = Job.objects.create(account=self.account, game_account=self.ga, node=node, action_code=1002,
                                   status="scheduled", inputs_json="{}", timeout_sec=1800)
        ConstructionResourceReservation.objects.create(job=other, account=self.account, game_account=self.ga, city_id="3",
                                                       city_name="Fora", resource="wood", reserved_local_amount=3_000)
        tables = {key: _rows(40) for key in set(cp.BUILDING_TO_IKA_TOOLS.values())}
        patch = mock.patch.object(cp, "get_ika_tools_tables", return_value=tables)
        patch.start()
        self.addCleanup(patch.stop)
        self.plan = cp.build_construction_plan_preview(game_account=self.ga, steps=[
            {"city_id": "1", "building_id": "optician", "building_position": "7", "mode": "upgrade", "target_level": 33},
            {"city_id": "2", "building_id": "optician", "building_position": "7", "mode": "upgrade", "target_level": 32},
        ])
        self.supply = cp.build_external_supply(self.ga, self.plan)
        self.rows = {row["city_name"]: row for row in self.supply["rows"]}

    def test_a_city_of_the_plan_gives_only_what_is_left_after_its_own_steps(self):
        used = sum(step["reserved_local"]["wood"] for step in self.plan.steps if step["city_id"] == "2")
        self.assertGreater(used, 0)
        self.assertEqual(self.rows["Rica"]["free"]["wood"], 200_000 - used - cp.ORIGIN_RESERVE_DEFAULT)
        self.assertTrue(self.rows["Rica"]["in_plan"])

    def test_a_city_that_spends_everything_gives_nothing(self):
        self.assertEqual(self.rows["Pobre"]["free"]["wood"], 0)
        self.assertFalse(self.rows["Pobre"]["gives"])

    def test_what_another_job_reserved_and_the_account_minimum_stay(self):
        self.assertEqual(self.rows["Fora"]["free"]["wood"], 80_000 - 3_000 - cp.ORIGIN_RESERVE_DEFAULT)
        self.assertEqual(self.rows["Fora"]["held"], {"wood": 3_000})

    def test_wine_keeps_the_tavern_hours(self):
        self.assertEqual(self.rows["Vinhedo"]["free"]["wine"], 60_000 - cp.ORIGIN_RESERVE_DEFAULT - 200 * cp.WINE_GUARD_HOURS)

    def test_the_real_shortfall_is_what_the_cities_cannot_cover(self):
        missing = self.plan.missing["wood"]
        self.assertGreater(missing, 0)
        free = sum(row["free"]["wood"] for row in self.supply["rows"])
        self.assertEqual(self.supply["free"]["wood"], free)
        self.assertEqual(self.supply["real"]["wood"], max(missing - free, 0))

    def test_the_market_minimum_is_not_used_but_the_distribution_reserve_is(self):
        self.assertEqual(self.supply["min_stock"], cp.ORIGIN_RESERVE_DEFAULT)   # market_min_stock is 500.000 here
        Job.objects.create(account=self.account, game_account=self.ga, node=self.node, action_code=cp.DISTRIBUTE_ACTION,
                           status="scheduled", inputs_json='{"origin_reserve_stock": 10000}', timeout_sec=1800)
        supply = cp.build_external_supply(self.ga, self.plan)
        self.assertEqual(supply["min_stock"], 10_000)
        self.assertEqual({row["city_name"]: row for row in supply["rows"]}["Fora"]["free"]["wood"], 80_000 - 3_000 - 10_000)

    def test_the_existing_cards_carry_the_extra_numbers(self):
        self.plan.external = self.supply
        html = render_to_string("jobs/partials/construction_plan_preview.html", {
            "plan_preview": self.plan, "preview": None, "ika_tools_url": "", "action_code": 1002,
            "resource_labels": cp.RESOURCE_LABELS, "resource_icons": cp.RESOURCE_ICON_MAP})
        self.assertIn("+ (outras cidades)", html)
        self.assertIn("Falta trazer", html)
        self.assertIn("Outras cidades da conta", html)
        self.assertIn("reservados em outro job", html)
        self.assertIn("só a sobra depois das etapas dela", html)
