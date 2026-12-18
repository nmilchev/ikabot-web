"""N-357: the construction preview truncates the discounted cost, like the game (it showed 1 more)."""

from django.test import SimpleTestCase

from apps.jobs.services.construction_preview import _cost_after_reduction


class DiscountedCostTests(SimpleTestCase):
    def test_hideout_34_matches_the_game(self):
        # Esconderijo 33 -> 34 with 54% off: the game shows 33.269 and 16.164 (the hub showed 33.270 and 16.165)
        self.assertEqual(_cost_after_reduction(72324, 14, 40), 33269)
        self.assertEqual(_cost_after_reduction(35141, 14, 40), 16164)

    def test_an_exact_value_keeps_every_unit(self):
        self.assertEqual(_cost_after_reduction(1000, 14, 36), 500)
        self.assertEqual(_cost_after_reduction(2900, 14, 0), 2494)

    def test_nothing_to_pay_and_no_negative_cost(self):
        self.assertEqual(_cost_after_reduction(0, 14, 10), 0)
        self.assertEqual(_cost_after_reduction(500, 60, 50), 0)
