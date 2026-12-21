"""Read-only collector for publicly listed PENNY CZ offers."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SOURCE_URL = "https://www.penny.cz/"
STORE = "PENNY"
LOCAL_TZ = ZoneInfo("Europe/Prague")
DATE_RE = re.compile(
    r"od\s*(?:po|út|ut|st|čt|ct|pá|pa|so|ne)?\s*(\d{1,2})\.(\d{1,2})\.(\d{4})"
    r".*?do\s*(?:po|út|ut|st|čt|ct|pá|pa|so|ne)?\s*(\d{1,2})\.(\d{1,2})\.(\d{4})",
    re.I | re.S,
)
PRICE_RE = re.compile(r"(\d{1,4}[,.]\d{2})\s*Kč", re.I)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


class ProductCardParser(HTMLParser):
    """Extract text grouped by product headings from PENNY's public offer page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cards: list[dict] = []
        self._heading_depth = 0
        self._heading_text = ""
        self._current: dict | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "h3":
            if self._current and self._current.get("name"):
                self.cards.append(self._current)
            self._current = {"name": "", "text": ""}
            self._heading_text = ""
            self._heading_depth = 1

    def handle_data(self, data):
        if self._heading_depth:
            self._heading_text += " " + data
        elif self._current is not None:
            self._current["text"] += " " + data

    def handle_endtag(self, tag):
        if tag == "h3" and self._heading_depth:
            self._current["name"] = re.sub(r"\s+", " ", self._heading_text).strip()
            self._heading_depth = 0

    def close(self):
        super().close()
        if self._current and self._current.get("name"):
            self.cards.append(self._current)


def _matches(product, name: str, text: str) -> bool:
    haystack = normalize(name + " " + text)
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    synonyms = [normalize(item) for item in (product.synonyms or "").split(",") if item.strip()]
    if not terms:
        return False
    hits = sum(term in haystack.split() for term in terms)
    return hits >= min(2, len(terms)) or any(item and item in haystack for item in synonyms)


def _parse_dates(text: str):
    match = DATE_RE.search(text.replace("\u00a0", " "))
    if not match:
        return None, None
    d1, m1, y1, d2, m2, y2 = map(int, match.groups())
    start = datetime(y1, m1, d1, tzinfo=LOCAL_TZ).replace(tzinfo=None)
    end = datetime(y2, m2, d2, 23, 59, 59, tzinfo=LOCAL_TZ).replace(tzinfo=None)
    return start, end


def _parse_prices(text: str):
    values = [float(value.replace(",", ".")) for value in PRICE_RE.findall(text)]
    if not values:
        return None, None
    return values[0], values[1] if len(values) > 1 else None


def collect_penny(products: list) -> dict:
    request = Request(SOURCE_URL, headers={"User-Agent": "MarthasDealTracker/0.4.0 (personal price tracker)"})
    with urlopen(request, timeout=25) as response:
        raw = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
    html = raw.decode(charset, errors="replace")
    parser = ProductCardParser()
    parser.feed(html)
    parser.close()

    candidates = []
    for product in products:
        if not product.active:
            continue
        for card in parser.cards:
            name, text = card["name"], card["text"]
            if not _matches(product, name, text):
                continue
            price, regular = _parse_prices(text)
            if price is None:
                continue
            valid_from, valid_to = _parse_dates(text)
            candidates.append({
                "product_id": product.id,
                "product_name": product.name,
                "matched_text": (name + " " + re.sub(r"\s+", " ", text)).strip()[:500],
                "price": price,
                "regular_price": regular,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "source_url": SOURCE_URL,
                "store": STORE,
                "match_type": "name",
                "requires_review": True,
            })

    unique = {}
    for item in candidates:
        key = (item["product_id"], item["price"], item["valid_from"], item["valid_to"])
        unique[key] = item
    return {
        "store": STORE,
        "source_url": SOURCE_URL,
        "fetched_at": datetime.now(LOCAL_TZ).isoformat(),
        "matched_count": len(unique),
        "offers": list(unique.values()),
        "message": "Výsledky jsou pouze návrhy z veřejné nabídky PENNY. Před uložením ověř cenu, balení a platnost.",
    }
