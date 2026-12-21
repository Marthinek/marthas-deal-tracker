import unittest

from app.collectors.loyalty import detect_loyalty_condition
from app.collectors.billa import _price_for_product_line


class LoyaltyDetectionTests(unittest.TestCase):
    def test_explicit_store_card_is_high_confidence(self):
        result = detect_loyalty_condition("Kaufland", "Pouze s Kaufland Card 89,90 Kč")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_program"], "Kaufland Card")
        self.assertEqual(result["loyalty_confidence"], "high")

    def test_generic_card_wording_is_medium_confidence(self):
        result = detect_loyalty_condition("BILLA", "Cena pouze s věrnostní kartou")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "medium")

    def test_billa_with_club_is_detected(self):
        result = detect_loyalty_condition("BILLA", "Lindor 200 g 100 g = 59,45 Kč s Klubem")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "high")
        self.assertEqual(result["loyalty_matched_phrase"], "s klubem")

    def test_billa_without_club_is_not_a_loyalty_condition(self):
        result = detect_loyalty_condition("BILLA", "16,63 Kč bez Klubu")
        self.assertFalse(result["loyalty_required"])

    def test_app_wording_is_detected(self):
        result = detect_loyalty_condition("Albert", "Cena v aplikaci Můj Albert")
        self.assertTrue(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "high")

    def test_unrelated_text_is_not_flagged(self):
        result = detect_loyalty_condition("PENNY", "Akční cena 49,90 Kč")
        self.assertFalse(result["loyalty_required"])
        self.assertEqual(result["loyalty_confidence"], "none")


class BillaPriceParsingTests(unittest.TestCase):
    def test_converts_unit_price_using_explicit_pack_size(self):
        self.assertEqual(_price_for_product_line("Lindor Pralinky 200 g 100 g = 59,45 Kč s Klubem"),
                         (118.9, "Cena přepočtená z ceny za 100 g podle uvedené gramáže."))

    def test_does_not_treat_unit_price_as_pack_price_without_pack_size(self):
        self.assertIsNone(_price_for_product_line("Lindor Pralinky 100 g = 59,45 Kč s Klubem"))

    def test_ignores_multiple_prices(self):
        self.assertIsNone(_price_for_product_line("Lindor Pralinky 200 g 59,45 Kč 64,95 Kč"))

    def test_does_not_take_price_from_neighboring_product_line(self):
        self.assertIsNone(_price_for_product_line("Kuřecí prsní řízky 1 kg = 1066,53 Kč"))


if __name__ == "__main__":
    unittest.main()
