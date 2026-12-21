"""Read-only BILLA CZ flyer collector.

Discovers PDF flyers linked from BILLA's official public flyer pages and
extracts selectable PDF text. Suggestions are for manual review only.
"""
from __future__ import annotations

import io
from html import unescape
import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader

SOURCE_URL = "https://www.billa.cz/akcni-letaky"
STORE = "BILLA"
LOCAL_TZ = ZoneInfo("Europe/Prague")
PRICE_RE = re.compile(r"(?<!\d)(\d{1,4}[,.]\d{2})\s*Kč", re.I)
DATE_RE = re.compile(
    r"(?:od\s*(?:pondělí|úterý|středa|čtvrtek|pátek|sobota|neděle)?\s*)?"
    r"(\d{1,2})\.\s*(\d{1,2})\.\s*"
    r"(?:do|[-–])\s*(?:pondělí|úterý|středa|čtvrtek|pátek|sobota|neděle)?\s*"
    r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})",
    re.I,
)
LOYALTY_RE = re.compile(r"billa\s*klub|klubov[áa]\s+cena|s\s+billa\s+klub", re.I)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


class PageLinksParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self._current: dict | None = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._current = {"href": attrs["href"], "text": ""}

    def handle_data(self, data):
        if self._current is not None:
            self._current["text"] += " " + data

    def handle_endtag(self, tag):
        if tag == "a" and self._current is not None:
            self.links.append({
                "href": self._current["href"],
                "text": re.sub(r"\s+", " ", self._current["text"]).strip(),
            })
            self._current = None


def _fetch(url: str, timeout: int = 25) -> tuple[bytes, str, int]:
    request = Request(url, headers={"User-Agent": "MarthasDealTracker/0.4.4 (personal price tracker)"})
    with urlopen(request, timeout=timeout) as response:
        return response.read(), response.headers.get("Content-Type", ""), getattr(response, "status", 200)


def _decode_url(value: str) -> str:
    """Decode HTML entities and JavaScript-style escaped URL characters."""
    value = unescape(value.strip().strip("\"'"))
    value = value.replace(r"\/", "/")
    value = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda match: chr(int(match.group(1), 16)),
        value,
    )
    value = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda match: chr(int(match.group(1), 16)),
        value,
    )
    return value.strip()


def _is_billa_page(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.netloc.casefold() in {"www.billa.cz", "billa.cz"}


def _is_flyer_pdf(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc.casefold() == "view.publitas.com"
        and parsed.path.casefold().endswith(".pdf")
    )


def _discover_flyers() -> list[dict]:
    """Follow official BILLA flyer tabs and collect their linked PDF downloads."""
    queue = [(SOURCE_URL, "Aktuální letáky"), ("https://www.billa.cz/letaky-billa", "Letáky do prodejen")]
    visited_pages: set[str] = set()
    flyers: list[dict] = []
    flyer_urls: set[str] = set()

    while queue and len(visited_pages) < 6 and len(flyers) < 12:
        page_url, page_label = queue.pop(0)
        if page_url in visited_pages:
            continue
        visited_pages.add(page_url)
        raw, _, _ = _fetch(page_url)
        page_html = raw.decode("utf-8", errors="replace")
        parser = PageLinksParser()
        parser.feed(page_html)

        # CMS data may contain JSON-style escaped slashes (\/ and \u002F).
        embedded = re.findall(r"""["']([^"']+\.pdf(?:\?[^"']*)?)["']""", page_html, re.I)

        for link in parser.links:
            decoded_href = _decode_url(link["href"])
            target = urljoin(page_url, decoded_href)
            label = link["text"]
            if _is_flyer_pdf(target):
                if target not in flyer_urls:
                    flyer_urls.add(target)
                    flyers.append({"url": target, "label": label or page_label or "BILLA leták"})
            elif _is_billa_page(target) and (
                "letaky-billa" in target.casefold() or "akcni-letaky" in target.casefold()
            ) and target not in visited_pages and all(item[0] != target for item in queue):
                queue.append((target, label or page_label))

        for raw_url in embedded:
            decoded_url = _decode_url(raw_url)
            target = urljoin(page_url, decoded_url)
            if _is_flyer_pdf(target) and target not in flyer_urls:
                flyer_urls.add(target)
                flyers.append({"url": target, "label": page_label or "BILLA leták"})

    return flyers[:12]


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


def _parse_dates(text: str):
    match = DATE_RE.search(text.replace("\u00a0", " "))
    if not match:
        return None, None
    d1, m1, d2, m2, year = map(int, match.groups())
    try:
        start = datetime(year, m1, d1, tzinfo=LOCAL_TZ).replace(tzinfo=None)
        end = datetime(year, m2, d2, 23, 59, 59, tzinfo=LOCAL_TZ).replace(tzinfo=None)
    except ValueError:
        return None, None
    return start, end


def collect_billa(products: list) -> dict:
    flyers = _discover_flyers()
    candidates = []
    scanned_documents = 0
    failed_documents = 0
    document_diagnostics = []

    for flyer in flyers:
        diagnostic = {
            "label": flyer["label"],
            "url": flyer["url"],
            "status": "pending",
        }
        try:
            pdf_bytes, content_type, http_status = _fetch(flyer["url"], timeout=35)
            diagnostic["http_status"] = http_status
            diagnostic["content_type"] = content_type or None
            diagnostic["size_bytes"] = len(pdf_bytes)
            if "pdf" not in content_type.casefold() and not pdf_bytes.startswith(b"%PDF"):
                diagnostic.update({
                    "status": "not_pdf",
                    "error": "Server nevrátil PDF dokument.",
                })
                failed_documents += 1
                document_diagnostics.append(diagnostic)
                continue
            pages = _extract_pdf_text(pdf_bytes)
            scanned_documents += 1
            text_pages = len(pages)
            text_chars = sum(len(page_text) for _, page_text in pages)
            diagnostic.update({
                "status": "scanned" if text_chars else "no_text",
                "page_count": len(PdfReader(io.BytesIO(pdf_bytes)).pages),
                "text_pages": text_pages,
                "text_characters": text_chars,
            })
            if not text_chars:
                diagnostic["error"] = "PDF neobsahuje extrahovatelný text; může jít o obrazový leták."
        except Exception as exc:
            failed_documents += 1
            diagnostic.update({
                "status": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc)[:300] or "Neznámá chyba při načítání nebo parsování PDF.",
            })
            document_diagnostics.append(diagnostic)
            continue
        document_diagnostics.append(diagnostic)

        all_text = " ".join(text for _, text in pages)
        valid_from, valid_to = _parse_dates(all_text)
        flyer_label = flyer["label"]
        flyer_is_club = bool(re.search(r"billa\s*klub", flyer_label, re.I))

        for product in products:
            if not product.active:
                continue
            for page_number, page_text in pages:
                lines = [line.strip() for line in page_text.splitlines() if line.strip()]
                for index, line in enumerate(lines):
                    context = " ".join(lines[max(0, index - 2):min(len(lines), index + 4)])
                    if not _matches(product, line + " " + context):
                        continue
                    prices = [float(value.replace(",", ".")) for value in PRICE_RE.findall(context)]
                    # Do not guess between shelf, unit, crossed-out and loyalty prices.
                    if len(prices) != 1:
                        continue
                    loyalty = flyer_is_club or bool(LOYALTY_RE.search(context))
                    candidates.append({
                        "product_id": product.id,
                        "product_name": product.name,
                        "matched_text": context[:700],
                        "price": prices[0],
                        "regular_price": None,
                        "valid_from": valid_from,
                        "valid_to": valid_to,
                        "source_url": flyer["url"],
                        "store": STORE,
                        "flyer_page": page_number,
                        "flyer_label": flyer_label,
                        "loyalty_required": loyalty,
                        "loyalty_program": "BILLA klub" if loyalty else None,
                        "match_type": "pdf_text",
                        "requires_review": True,
                        "price_note": (
                            "Cena může být podmíněna členstvím v BILLA klubu; ověř podmínky a variantu."
                            if loyalty else
                            "Automaticky nalezena jediná cena v textu; ověř běžnou či klubovou cenu, balení a platnost."
                        ),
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
        "failed_documents": failed_documents,
        "discovered_documents": len(flyers),
        "document_diagnostics": document_diagnostics,
        "matched_count": len(unique),
        "offers": list(unique.values()),
        "message": (
            "Návrhy z veřejných PDF letáků BILLA. Velký, malý, klubový a regionální leták "
            "se mohou lišit; ověř prodejnu, cenu, balení, platnost a podmínky BILLA klubu. "
            "Výsledky se automaticky neukládají."
        ),
    }
