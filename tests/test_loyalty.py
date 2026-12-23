import unittest

from app.collectors.loyalty import detect_loyalty_condition
from types import SimpleNamespace
from app.collectors.billa import _conflict_details, _deduplicate_candidates, _parse_flyer_dates, _price_for_product_line, _prices_for_product_block, _product_blocks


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

    def test_unit_price_basis_is_not_counted_as_package_size(self):
        parsed = _price_for_product_line("Lindor Pralinky 200 g 100 g = 59,45 Kč s Klubem")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], 118.90)

    def test_ignores_multiple_prices(self):
        self.assertIsNone(_price_for_product_line("Lindor Pralinky 200 g 59,45 Kč 64,95 Kč"))

    def test_does_not_take_price_from_neighboring_product_line(self):
        self.assertIsNone(_price_for_product_line("Kuřecí prsní řízky 1 kg = 1066,53 Kč"))


    def test_matches_product_across_separate_pdf_lines(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """Lindor
Pralinky
200 g
více druhů
100 g = 59,45 Kč s Klubem/"""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(_price_for_product_line(blocks[0])[0], 118.9)

    def test_does_not_attach_previous_neighbor_price_or_loyalty_text(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """s Klubem/
16,63 Kč bez Klubu
Lindor
Pralinky
200 g
více druhů
100 g = 64,95 Kč"""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        self.assertNotIn("16,63", blocks[0])
        self.assertNotIn("s Klubem", blocks[0])
        self.assertEqual(_price_for_product_line(blocks[0])[0], 129.9)

    def test_rejects_multiple_unit_prices_in_one_block(self):
        self.assertIsNone(_price_for_product_line(
            "Lindor Pralinky 200 g 100 g = 59,45 Kč 100 g = 64,95 Kč"
        ))

    def test_parses_billa_club_and_non_club_prices_separately(self):
        parsed = _prices_for_product_block(
            "Lindor Pralinky 200 g více druhů "
            "100 g = 59,45 Kč s Klubem/ 134,95 Kč bez Klubu"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 269.90)
        self.assertEqual(parsed["loyalty_price"], 118.90)
        self.assertTrue(parsed["loyalty_required"])
        self.assertEqual(parsed["price_label"], "Cena bez BILLA klubu")

    def test_accepts_single_unit_price_without_assuming_loyalty(self):
        parsed = _prices_for_product_block("Lindor Pralinky 200 g 100 g = 64,95 Kč")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 129.90)
        self.assertFalse(parsed["loyalty_required"])
        self.assertEqual(parsed["price_label"], "Cena z letáku – podmínka neurčena")

    def test_rejects_two_prices_without_explicit_separate_conditions(self):
        self.assertIsNone(_prices_for_product_block(
            "Lindor Pralinky 200 g 100 g = 59,45 Kč / 134,95 Kč"
        ))

    def test_rejects_two_prices_with_same_loyalty_condition(self):
        self.assertIsNone(_prices_for_product_block(
            "Lindor Pralinky 200 g 100 g = 59,45 Kč s Klubem / 64,95 Kč s Klubem"
        ))

    def test_joins_second_price_on_line_after_explicit_slash(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """Lindor
Pralinky
200 g
více druhů
100 g = 59,45 Kč s Klubem/
134,95 Kč bez Klubu
Další výrobek
"""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        parsed = _prices_for_product_block(blocks[0])
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 269.90)
        self.assertEqual(parsed["loyalty_price"], 118.90)
        self.assertEqual(parsed["price_label"], "Cena bez BILLA klubu")

    def test_does_not_append_neighbour_price_without_slash_continuation(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """Lindor
Pralinky
200 g
100 g = 59,45 Kč s Klubem
Další výrobek 99,90 Kč
"""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        self.assertNotIn("99,90", blocks[0])
        parsed = _prices_for_product_block(blocks[0])
        self.assertEqual(parsed["price"], 118.90)
        self.assertIsNone(parsed["loyalty_price"])

    def test_validity_label_marks_missing_dates_as_unverified(self):
        from app.collectors.billa import _validity_label
        self.assertEqual(_validity_label(None, None), "Platnost neověřena")

    def test_validity_label_distinguishes_expired_and_upcoming(self):
        from datetime import datetime
        from app.collectors.billa import _validity_label
        now = datetime(2026, 12, 22, 12, 0)
        self.assertEqual(
            _validity_label(datetime(2026, 12, 1), datetime(2026, 12, 20), now),
            "Ukončená nabídka",
        )
        self.assertEqual(
            _validity_label(datetime(2026, 12, 23), datetime(2026, 12, 31), now),
            "Připravovaná nabídka",
        )

    def test_deduplicates_unlabelled_hit_covered_by_explicit_club_pair(self):
        from datetime import datetime
        paired = {
            "product_id": 3, "store": "BILLA", "price": 269.90,
            "regular_price": None, "loyalty_price": 118.90,
            "loyalty_required": True,
            "valid_from": datetime(2026, 12, 16),
            "valid_to": datetime(2026, 12, 31),
            "source_url": "https://example.test/club.pdf",
            "flyer_page": 1, "flyer_label": "Klubový leták",
        }
        standalone = {
            "product_id": 3, "store": "BILLA", "price": 118.90,
            "regular_price": None, "loyalty_price": None,
            "loyalty_required": False,
            "valid_from": datetime(2026, 12, 17),
            "valid_to": datetime(2026, 12, 24),
            "source_url": "https://example.test/regular.pdf",
            "flyer_page": 4, "flyer_label": "Velký leták",
        }
        result = _deduplicate_candidates([standalone, paired])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["price"], 269.90)
        self.assertEqual(result[0]["loyalty_price"], 118.90)
        self.assertTrue(result[0]["loyalty_required"])
        self.assertEqual(len(result[0]["sources"]), 2)

    def test_keeps_unlabelled_price_when_pair_validity_does_not_overlap(self):
        from datetime import datetime
        paired = {
            "product_id": 3, "store": "BILLA", "price": 269.90,
            "regular_price": None, "loyalty_price": 118.90,
            "loyalty_required": True,
            "valid_from": datetime(2026, 12, 1),
            "valid_to": datetime(2026, 12, 10),
            "source_url": "https://example.test/club.pdf",
            "flyer_page": 1, "flyer_label": "Klubový leták",
        }
        standalone = {
            "product_id": 3, "store": "BILLA", "price": 118.90,
            "regular_price": None, "loyalty_price": None,
            "loyalty_required": False,
            "valid_from": datetime(2026, 12, 11),
            "valid_to": datetime(2026, 12, 20),
            "source_url": "https://example.test/regular.pdf",
            "flyer_page": 4, "flyer_label": "Velký leták",
        }
        self.assertEqual(len(_deduplicate_candidates([standalone, paired])), 2)

    def test_deduplicates_same_price_pair_from_overlapping_flyers(self):
        from datetime import datetime
        base = {
            "product_id": 3, "store": "BILLA", "price": 269.90,
            "regular_price": None, "loyalty_price": 118.90,
            "valid_from": datetime(2026, 12, 16),
            "valid_to": datetime(2026, 12, 31),
            "source_url": "https://example.test/large.pdf",
            "flyer_page": 1, "flyer_label": "Velký leták",
        }
        second = dict(base)
        second.update({
            "valid_from": datetime(2026, 12, 17),
            "valid_to": datetime(2026, 12, 24),
            "source_url": "https://example.test/small.pdf",
            "flyer_page": 4, "flyer_label": "Malý leták",
        })
        result = _deduplicate_candidates([base, second])
        self.assertEqual(len(result), 1)
        self.assertEqual(len(result[0]["sources"]), 2)
        self.assertEqual(result[0]["valid_from"], datetime(2026, 12, 16))
        self.assertEqual(result[0]["valid_to"], datetime(2026, 12, 31))

    def test_recovers_validity_from_double_encoded_pdf_filename(self):
        url = (
            "https://view.publitas.com/64069/3625601/pdfs/example.pdf?"
            "response-content-disposition=attachment%3B+filename%2A%3DUTF-8%27%27"
            "BILLA.cz%2520-%2520V%25C3%25A1no%25C4%258Dn%25C3%25AD%2520mal%25C3%25BD"
            "%2520let%25C3%25A1k%252021.%252012.%2520-%252024.12.%25202026.pdf"
        )
        start, end = _parse_flyer_dates("Lindor Pralinky 200 g 100 g = 64,95 Kč", url)
        self.assertEqual(start.isoformat(), "2026-12-21T00:00:00")
        self.assertEqual(end.isoformat(), "2026-12-24T23:59:59")

    def test_keeps_unknown_validity_when_filename_has_no_date(self):
        start, end = _parse_flyer_dates(
            "Lindor Pralinky 200 g 100 g = 64,95 Kč",
            "https://view.publitas.com/64069/example.pdf",
        )
        self.assertIsNone(start)
        self.assertIsNone(end)

    def test_keeps_different_overlapping_prices_separate(self):
        from datetime import datetime
        first = {
            "product_id": 3, "store": "BILLA", "price": 269.90,
            "regular_price": None, "loyalty_price": 118.90,
            "loyalty_required": True,
            "valid_from": datetime(2026, 12, 16), "valid_to": datetime(2026, 12, 31),
            "source_url": "https://example.test/club.pdf", "flyer_page": 1, "flyer_label": "Klubový leták",
        }
        second = {
            "product_id": 3, "store": "BILLA", "price": 129.90,
            "regular_price": None, "loyalty_price": None, "loyalty_required": False,
            "valid_from": datetime(2026, 12, 16), "valid_to": datetime(2026, 12, 31),
            "source_url": "https://example.test/large.pdf", "flyer_page": 27, "flyer_label": "Velký leták",
        }
        result = _deduplicate_candidates([first, second])
        self.assertEqual(len(result), 2)
        self.assertNotEqual(result[0]["price"], result[1]["price"])


    def test_conflict_details_include_other_flyer_source_and_page(self):
        other = {
            "price": 129.90,
            "price_label": "Cena z letáku – podmínka neurčena",
            "flyer_label": "Velký leták",
            "flyer_page": 27,
            "source_url": "https://example.test/large.pdf",
            "matched_text": "Lindor Pralinky 200 g 100 g = 64,95 Kč",
        }
        details = _conflict_details([other])
        self.assertEqual(details[0]["price"], 129.90)
        self.assertEqual(details[0]["flyer_page"], 27)
        self.assertEqual(details[0]["flyer_label"], "Velký leták")
        self.assertEqual(details[0]["source_url"], "https://example.test/large.pdf")
        self.assertEqual(details[0]["matched_text"], other["matched_text"])


    def test_page_super_wednesday_overrides_general_flyer_validity(self):
        from datetime import datetime
        from app.collectors.billa import _parse_page_validity
        start, end = _parse_page_validity(
            "KAŽDÝ DEN VÝHODNĚ SUPER STŘEDA 16. 12. Lindor Pralinky",
            datetime(2026, 12, 16), datetime(2026, 12, 31, 23, 59, 59),
        )
        self.assertEqual(start, datetime(2026, 12, 16))
        self.assertEqual(end, datetime(2026, 12, 16, 23, 59, 59))

    def test_page_valid_from_overrides_flyer_start_and_keeps_flyer_end(self):
        from datetime import datetime
        from app.collectors.billa import _parse_page_validity
        flyer_end = datetime(2026, 12, 31, 23, 59, 59)
        start, end = _parse_page_validity(
            "PLATNOST OD 17.12. Lindor Pralinky 200 g",
            datetime(2026, 12, 16), flyer_end,
        )
        self.assertEqual(start, datetime(2026, 12, 17))
        self.assertEqual(end, flyer_end)

    def test_explicit_page_valid_from_takes_precedence_over_general_flyer_date_range(self):
        from datetime import datetime
        from app.collectors.billa import _parse_page_validity
        flyer_start = datetime(2026, 12, 16)
        flyer_end = datetime(2026, 12, 24, 23, 59, 59)
        page_text = """PLATNOST
OD 17. 12.
Lindor
Pralinky
200 g
více druhů
100 g = 64,95 Kč
Nabídka platí od středy 16. 12. do čtvrtka 24. 12. 2026."""
        self.assertEqual(
            _parse_page_validity(page_text, flyer_start, flyer_end),
            (datetime(2026, 12, 17), flyer_end),
        )

    def test_extracts_lindor_club_pair_when_slash_marker_is_on_its_own_line(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """Lindor
Pralinky
200 g
více
druhů
100 g = 64,95 Kč
s Klubem/
134,95 Kč bez Klubu
Emco
Super ovocný hadík
PLATNOST
OD 17. 12."""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        self.assertIn("s Klubem/", blocks[0])
        self.assertIn("134,95 Kč bez Klubu", blocks[0])
        parsed = _prices_for_product_block(blocks[0])
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 269.90)
        self.assertEqual(parsed["loyalty_price"], 129.90)
        self.assertTrue(parsed["loyalty_required"])

    def test_cover_date_range_accepts_czech_weekday_declensions(self):
        from datetime import datetime
        start, end = _parse_flyer_dates(
            "Nabídka platí od středy 16. 12. do čtvrtka 24. 12. 2026.",
            "https://view.publitas.com/64069/example.pdf",
        )
        self.assertEqual(start, datetime(2026, 12, 16))
        self.assertEqual(end, datetime(2026, 12, 24, 23, 59, 59))

    def test_realistic_lindor_page_27_uses_page_start_and_cover_end(self):
        from datetime import datetime
        from app.collectors.billa import _parse_page_validity
        page = """SUPER
CENA
Lindor
Pralinky
200 g
více
druhů
100 g = 64,95 Kč
s Klubem/
134,95 Kč bez Klubu
Emco
Super ovocný hadík
PLATNOST
OD 17. 12."""
        flyer_start = datetime(2026, 12, 16)
        flyer_end = datetime(2026, 12, 24, 23, 59, 59)
        self.assertEqual(
            _parse_page_validity(page, flyer_start, flyer_end),
            (datetime(2026, 12, 17), flyer_end),
        )

    def test_page_validity_falls_back_to_flyer_dates_without_page_marker(self):
        from datetime import datetime
        from app.collectors.billa import _parse_page_validity
        flyer_start = datetime(2026, 12, 16)
        flyer_end = datetime(2026, 12, 31, 23, 59, 59)
        self.assertEqual(
            _parse_page_validity("Lindor Pralinky 200 g 100 g = 64,95 Kč", flyer_start, flyer_end),
            (flyer_start, flyer_end),
        )

    def test_page_specific_periods_do_not_create_false_price_conflict(self):
        from datetime import datetime
        from app.collectors.billa import _candidate_periods_overlap
        wednesday = {"valid_from": datetime(2026, 12, 16), "valid_to": datetime(2026, 12, 16, 23, 59, 59)}
        regular = {"valid_from": datetime(2026, 12, 17), "valid_to": datetime(2026, 12, 31, 23, 59, 59)}
        self.assertFalse(_candidate_periods_overlap(wednesday, regular))

if __name__ == "__main__":
    unittest.main()
