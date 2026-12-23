import unittest
from datetime import datetime
from types import SimpleNamespace

from app.collectors.albert import (
    _parse_dates,
    _parse_page_validity,
    _parse_price_block,
    _product_blocks,
    _resources_from_html,
    _validity_label,
)


class AlbertDateTests(unittest.TestCase):
    def test_cover_range_accepts_czech_weekday_declensions(self):
        start, end = _parse_dates(
            "Od středy 16. 12. do neděle 20. 12. 2026"
        )
        self.assertEqual(start, datetime(2026, 12, 16))
        self.assertEqual(end, datetime(2026, 12, 20, 23, 59, 59))

    def test_cover_range_allows_albert_domain_between_dates(self):
        start, end = _parse_dates(
            "Od středy 16. 12. 2026 www.albert.cz do neděle 20. 12. 2026"
        )
        self.assertEqual(start, datetime(2026, 12, 16))
        self.assertEqual(end, datetime(2026, 12, 20, 23, 59, 59))

    def test_range_with_year_on_both_dates(self):
        start, end = _parse_dates("21.12.2026 – 24.12.2026")
        self.assertEqual(start, datetime(2026, 12, 21))
        self.assertEqual(end, datetime(2026, 12, 24, 23, 59, 59))

    def test_compact_same_month_range(self):
        start, end = _parse_dates("Akce platí od 11.–13.12.2026")
        self.assertEqual(start, datetime(2026, 12, 11))
        self.assertEqual(end, datetime(2026, 12, 13, 23, 59, 59))

    def test_specific_page_range_overrides_flyer_period(self):
        flyer_start = datetime(2026, 12, 1)
        flyer_end = datetime(2026, 12, 31, 23, 59, 59)
        self.assertEqual(
            _parse_page_validity(
                "Akce platí v prodejnách od 11.12. do 13.12.2026",
                flyer_start,
                flyer_end,
            ),
            (datetime(2026, 12, 11), datetime(2026, 12, 13, 23, 59, 59)),
        )

    def test_page_end_date_keeps_flyer_start(self):
        flyer_start = datetime(2026, 12, 1)
        flyer_end = datetime(2026, 12, 31, 23, 59, 59)
        self.assertEqual(
            _parse_page_validity("Tato nabídka platí do 9. 12. 2026", flyer_start, flyer_end),
            (flyer_start, datetime(2026, 12, 9, 23, 59, 59)),
        )

    def test_missing_dates_are_not_claimed_current(self):
        self.assertEqual(_validity_label(None, None), "Platnost neověřena")


class AlbertPriceTests(unittest.TestCase):
    def test_explicit_muj_albert_and_non_app_prices(self):
        parsed = _parse_price_block(
            "Veselá kráva 120 g Cena bez aplikace: 34,90 Kč "
            "Cena s aplikací Můj Albert: 20,90 Kč Běžná cena: 53,90 Kč"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 34.90)
        self.assertEqual(parsed["loyalty_price"], 20.90)
        self.assertEqual(parsed["regular_price"], 53.90)
        self.assertTrue(parsed["loyalty_required"])
        self.assertEqual(parsed["loyalty_program"], "Můj Albert")

    def test_unit_price_pair_is_converted_using_pack_size(self):
        parsed = _parse_price_block(
            "Zottarella 125 g 100 g = 21,52 Kč bez Aplikace / "
            "19,12 Kč Aplikace"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 26.9)
        self.assertEqual(parsed["loyalty_price"], 23.9)
        self.assertTrue(parsed["loyalty_required"])

    def test_unit_price_pair_without_pack_size_is_rejected(self):
        self.assertIsNone(
            _parse_price_block(
                "100 g = 21,52 Kč bez Aplikace / 19,12 Kč Aplikace"
            )
        )

    def test_regular_price_is_not_mistaken_for_offer_price(self):
        parsed = _parse_price_block(
            "Mysli 750 g Akční cena: 79,90 Kč Běžná cena: 125,90 Kč"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["price"], 79.90)
        self.assertEqual(parsed["regular_price"], 125.90)

    def test_unlabelled_multiple_prices_are_rejected(self):
        self.assertIsNone(
            _parse_price_block("Produkt 250 g 39,90 Kč 59,90 Kč")
        )

    def test_product_block_contains_explicit_app_price_pair(self):
        product = SimpleNamespace(name="Lindor Pralinky", synonyms="")
        page = """Lindor
Pralinky
200 g
Cena bez aplikace: 269,90 Kč
Cena s aplikací Můj Albert: 239,90 Kč
Jiný výrobek
"""
        blocks = _product_blocks(page, product)
        self.assertEqual(len(blocks), 1)
        parsed = _parse_price_block(blocks[0])
        self.assertEqual(parsed["price"], 269.90)
        self.assertEqual(parsed["loyalty_price"], 239.90)


class AlbertDiscoveryTests(unittest.TestCase):
    def test_discovers_official_pdf_and_online_viewer_links(self):
        html = """
        <a href="/flyer.pdf">Supermarket leták</a>
        <a href="https://letaky.albert.cz/51hm_akcni_letak/">Hypermarket leták</a>
        """
        resources = _resources_from_html(
            "https://www.albert.cz/aktualni-letaky",
            html,
        )
        urls = {item["url"] for item in resources}
        self.assertIn("https://www.albert.cz/flyer.pdf", urls)
        self.assertIn("https://letaky.albert.cz/51hm_akcni_letak/", urls)


if __name__ == "__main__":
    unittest.main()
