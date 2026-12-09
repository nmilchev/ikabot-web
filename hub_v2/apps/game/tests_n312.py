"""N-312: a freighter shipment has its own rule for asking Poseidon/Hermes (an account has only a few freighters,
so the merchant ships' minimum never let one ask)."""
from django.test import TestCase

from apps.game.services import miracle_rules
from apps.orgs.models import Organization


class FreighterRuleTests(TestCase):
    def test_defaults_and_what_the_agent_receives(self):
        rules = miracle_rules.agent_rules(None)
        self.assertEqual((rules["freighter_share"], rules["min_freighters"]), (50, 1))
        self.assertEqual((rules["ship_share"], rules["min_ships"]), (50, 10))

    def test_saved_apart_from_the_merchant_ships(self):
        org = Organization.objects.create(name="Org", slug="org")
        miracle_rules.save_rules(org, {"speed_on_shipments": "on", "ship_share": "15", "min_ships": "25",
                                       "freighter_share": "100", "min_freighters": "2"})
        rules = miracle_rules.agent_rules(org)
        self.assertEqual((rules["ship_share"], rules["min_ships"]), (15, 25))
        self.assertEqual((rules["freighter_share"], rules["min_freighters"]), (100, 2))

    def test_out_of_range_values_are_held_in(self):
        org = Organization.objects.create(name="Org", slug="org")
        miracle_rules.save_rules(org, {"freighter_share": "5", "min_freighters": "abc"})
        rules = miracle_rules.rules_for(org)
        self.assertEqual((rules["freighter_share"], rules["min_freighters"]), (10, 1))
