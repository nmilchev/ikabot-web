"""N-339: a slot that waits for a research (the Bureaucracy slot) is not a free slot and is never offered for a new building."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Account, GameAccount, Node
from apps.game.models import AccountSnapshot
from apps.jobs.views.create import _construction_city_data


def _city(**extra):
    return {
        "id": "1", "name": "Addio", "tradegood": 1,
        "buildings": [
            {"position": 0, "building": "townHall", "level": 16, "type": "land"},
            {"position": 13, "building": "empty", "level": 0, "type": "land"},
            {"position": 15, "building": "empty", "level": 0, "type": "land"},
        ],
        **extra,
    }


class LockedSlotOptionsTests(TestCase):
    def test_locked_slot_is_left_out_of_free_slots_and_options(self):
        options = [{"building": "museum", "name": "Museu", "slot_types": ["land"], "available_positions": [13, 15], "preferred_position": 13}]
        city = _construction_city_data([_city(locked_positions=[13], available_build_options=options)])[0]
        self.assertEqual((city["empty_slots"], city["empty_slots_by_type"]["land"]), (1, [15]))
        self.assertEqual([(o["building"], o["available_positions"], o["preferred_position"]) for o in city["available_new_buildings"]],
                         [("museum", [15], 15)])

    def test_without_lock_information_both_slots_stay_free(self):
        city = _construction_city_data([_city()])[0]
        self.assertEqual(city["empty_slots_by_type"]["land"], [13, 15])

    def test_only_the_locked_slot_left_offers_nothing(self):
        options = [{"building": "museum", "name": "Museu", "slot_types": ["land"], "available_positions": [13], "preferred_position": 13}]
        city = _city(locked_positions=[13], available_build_options=options)
        city["buildings"] = city["buildings"][:2]
        prepared = _construction_city_data([city])[0]
        self.assertEqual((prepared["empty_slots"], prepared["available_new_buildings"]), (0, []))


class LockedSlotBoardTests(TestCase):
    def test_construction_panel_does_not_count_the_locked_slot(self):
        cache.clear()
        user = get_user_model().objects.create_user(username="n339", email="n339@example.com", password="secret123")
        account = Account.objects.create(node=Node.objects.create(name="node-n339"), label="Lobby N339", email="c@example.com", password_enc="x")
        ga = GameAccount.objects.create(account=account, lobby_account_id=7, server_id="s7-br", server_language="br", server_number=7, name="Carcereiro")
        AccountSnapshot.objects.create(account=account, game_account=ga, base_snapshot={}, military={},
                                       cities=[_city(locked_positions=[13])])
        self.client.force_login(user)
        response = self.client.get(reverse("game:construction"))
        self.assertEqual(response.status_code, 200)
        groups = response.context["idle_groups"]
        self.assertEqual([(group["name"], group["counts"]["free_slots"]) for group in groups], [("Carcereiro", 1)])
