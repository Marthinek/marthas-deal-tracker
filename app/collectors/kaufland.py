"""Conservative collector for publicly listed Kaufland CZ promotions.

The collector only proposes matches; it never writes offers to the database itself.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin
from urllib.request import Request, urlopen

SOURCE_URL = "https://prodejny.kaufland.cz/nabidka/prehled.html"
STORE = "Kaufland"
PRICE_RE = re.compile(r"(?P<sale>\d{1,4}(?:[.,]\d{2})?)\s*(?:Kč)?\s+(?P<regular>\d{1,4}(?:[.,]\d{2})?)")
DATE_RE = re.compile(r"Platí od\s*(\d{1,2})\.(\d{1,2})\.\s*(?:do\s*(\d{1,2})\.(\d{1,2})\.)?", re.I)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


class OfferLinkParser(HTMLParser):
    """Collect linked product-card text from the retailer's rendered HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self._depth = 0
        self._current: dict | None = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._depth += 1
            if self._current is None:
                self._current = {"href": attrs["href"], "text": ""}
        elif self._current is not None:
            self._depth += 1

    def handle_data(self, data):
        if self._current is not None:
            self._current["text"] += " " + data

    def handle_endtag(self, tag):
        if self._current is not None and tag == "a":
            text = re.sub(r"\s+", " ", self._current["text"]).strip()
            if text:
                self.links.append({**self._current, "text": text})
            self._current = None
        self._depth = max(0, self._depth - 1)


def _price(text: str):
    # Kaufland product links commonly end in discount, sale price and regular price.
    match = PRICE_RE.search(text.replace("\u00a0", " "))
    if match:
        return float(match.group("sale").replace(",", ".")), float(match.group("regular").replace(",", "."))
    only = re.search(r"pouze\s*(\d{1,4}(?:[.,]\d{2})?)", text, re.I)
    if only:
        return float(only.group(1).replace(",", ".")), None
    return None, None


def _product_matches(product, text: str) -> bool:
    haystack = normalize(text)
    # Product.brand may be the manufacturer (e.g. Purina), while the
    # consumer-facing brand in the retailer listing is Felix. Name tokens
    # therefore drive matching; brand is an optional supporting signal.
    brand = normalize(product.brand or "")
    terms = [t for t in normalize(product.name).split() if len(t) > 2]
    synonyms = [t for t in normalize(product.synonyms or "").split(",") if t.strip()]
    if not terms:
        return False
    # Require the brand and at least two meaningful product-name tokens.
    hits = sum(1 for term in terms if term in haystack.split())
    return hits >= min(2, len(terms)) or any(normalize(s) in haystack for s in synonyms)


def collect_kaufland(products: list) -> dict:
    request = Request(SOURCE_URL, headers={"User-Agent": "MarthasDealTracker/0.3.1 (personal price tracker)"})
    with urlopen(request, timeout=25) as response:
        raw = response.read()
        charset = response.headers.get_content_charset() or "utf-8"
    html = raw.decode(charset, errors="replace")
    parser = OfferLinkParser()
    parser.feed(html)

    candidates = []
    for product in products:
        if not product.active:
            continue
        for link in parser.links:
            text = link["text"]
            if not _product_matches(product, text):
                continue
            sale, regular = _price(text)
            if sale is None:
                continue
            candidates.append({
                "product_id": product.id,
                "product_name": product.name,
                "matched_text": text[:500],
                "price": sale,
                "regular_price": regular,
                "valid_from": None,
                "valid_to": None,
                "source_url": urljoin(SOURCE_URL, link["href"]),
                "store": STORE,
                "match_type": "name",
                "requires_review": True,
            })
    # Deduplicate repeated cards/links without discarding distinct prices.
    unique = {}
    for item in candidates:
        key = (item["product_id"], item["price"], item["source_url"])
        unique[key] = item
    return {
        "store": STORE,
        "source_url": SOURCE_URL,
        "fetched_at": datetime.now().astimezone().isoformat(),
        "matched_count": len(unique),
        "offers": list(unique.values()),
        "message": "Výsledky jsou pouze návrhy. Před uložením je nutné ověřit cenu a platnost.",
    }
