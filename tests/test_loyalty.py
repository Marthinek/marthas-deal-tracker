import unittest

from app.collectors.loyalty import detect_loyalty_condition


class LoyaltyDetectionTests(unittest.TestCase):
    def test_explicit_store_card_is_high_confidence(self):
        result = detect_loyalty_condition("Kaufland", "Pouze s Kaufland Card 89,90 Kč")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_program"], "Kaufland Card")
        self.assertEqual(result["loyalty_confidence"], "high")

    def test_generic_card_wording_is_medium_confidence(self):
        result = detect_loyalty_condition("BILLA", "Cena pouze s věrnostní kartou")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_program"], "BILLA klub")
        self.assertEqual(result["loyalty_confidence"], "medium")

    def test_app_wording_is_detected(self):
        result = detect_loyalty_condition("Albert", "Cena v aplikaci Můj Albert")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "high")

    def test_unrelated_text_is_not_flagged(self):
        result = detect_loyalty_condition("PENNY", "Akční cena 49,90 Kč")
        self.assertFalse(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "none")


if __name__ == "__main__":
    unittest.main()
