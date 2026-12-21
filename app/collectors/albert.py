"""Read-only Albert CZ flyer collector.

The official Albert flyer landing page links to public PDF leaflets. Text is
extracted from those PDFs; candidates are returned for manual review only.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader

SOURCE_URL = "https://www.albert.cz/aktualni-letaky"
STORE = "Albert"
LOCAL_TZ = ZoneInfo("Europe/Prague")
PDF_RE = re.compile(r"""https?://[^\s"'<>]+?\.pdf(?:\?[^\s"'<>]*)?|(?:href|src)\s*=\s*["']([^"']+\.pdf(?:\?[^"']*)?)["']""", re.I)
PRICE_RE = re.compile(r"(?<!\d)(\d{1,4}[,.]\d{2})\s*Kč", re.I)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


class PdfLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in {"href", "src"} and value and ".pdf" in value.casefold():
                self.links.append(value)


def _fetch(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "MarthasDealTracker/0.4.1 (personal price tracker)"})
    with urlopen(request, timeout=30) as response:
        return response.read()


def _matches(product, text: str) -> bool:
    haystack = normalize(text)
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    synonyms = [normalize(item) for item in (product.synonyms or "").split(",") if item.strip()]
    if not terms:
        return False
    hits = sum(term in haystack.split() for term in terms)
    return hits >= min(2, len(terms)) or any(item and item in haystack for item in synonyms)


def _extract_pdf_text(pdf_bytes: bytes) -> list[tuple[int, str]]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if text.strip():
            pages.append((page_number, re.sub(r"[ \t]+", " ", text)))
    return pages


def collect_albert(products: list) -> dict:
    html = _fetch(SOURCE_URL).decode("utf-8", errors="replace")
    parser = PdfLinkParser()
    parser.feed(html)
    # Some Albert pages expose flyer links in embedded page data rather than
    # ordinary anchors, so inspect quoted URL values as a secondary source.
    embedded_links = re.findall(r"""["']([^"']+\\.pdf(?:\\?[^"']*)?)["']""", html, re.I)
    links = []
    for raw_link in parser.links + embedded_links:
        url = urljoin(SOURCE_URL, raw_link.replace("&amp;", "&"))
        if urlparse(url).scheme == "https" and url not in links:
            links.append(url)

    candidates = []
    scanned_documents = 0
    for flyer_url in links[:12]:
        try:
            pages = _extract_pdf_text(_fetch(flyer_url))
            scanned_documents += 1
        except Exception:
            # One unavailable or image-only flyer must not block other flyers.
            continue

        for product in products:
            if not product.active:
                continue
            for page_number, page_text in pages:
                lines = [line.strip() for line in page_text.splitlines() if line.strip()]
                for index, line in enumerate(lines):
                    start, end = max(0, index - 2), min(len(lines), index + 4)
                    context = " ".join(lines[start:end])
                    if not _matches(product, line + " " + context):
                        continue
                    prices = [float(value.replace(",", ".")) for value in PRICE_RE.findall(context)]
                    # Do not guess which amount is the shelf price when the
                    # leaflet also contains a loyalty/app or crossed-out price.
                    if len(prices) != 1:
                        continue
                    candidates.append({
                        "product_id": product.id,
                        "product_name": product.name,
                        "matched_text": context[:700],
                        "price": prices[0],
                        "regular_price": None,
                        "valid_from": None,
                        "valid_to": None,
                        "source_url": flyer_url,
                        "store": STORE,
                        "flyer_page": page_number,
                        "match_type": "pdf_text",
                        "requires_review": True,
                        "price_note": "Automaticky nalezena jediná cena v textu; ověř cenu, variantu a případné podmínky aplikace.",
                    })

    unique = {}
    for item in candidates:
        key = (item["product_id"], item["price"], item["source_url"], item["flyer_page"])
        unique[key] = item
    return {
        "store": STORE,
        "source_url": SOURCE_URL,
        "fetched_at": datetime.now(LOCAL_TZ).isoformat(),
        "scanned_documents": scanned_documents,
        "matched_count": len(unique),
        "offers": list(unique.values()),
        "message": "Návrhy z veřejných PDF letáků Albert. Supermarketové a hypermarketové letáky mohou mít odlišné nabídky; ověř prodejnu, cenu, balení a podmínky Můj Albert. Výsledky se automaticky neukládají.",
    }
