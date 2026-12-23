"""Read-only Albert CZ collector for official supermarket and hypermarket flyers."""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader

SOURCE_URL = "https://www.albert.cz/aktualni-letaky"
STORE = "Albert"
LOCAL_TZ = ZoneInfo("Europe/Prague")
PRICE_RE = re.compile(r"(?<!\d)(\d{1,4}[,.]\d{2})\s*Kč", re.I)
APP_PRICE_RE = re.compile(
    r"cena\s+s\s+aplikac[ií](?:\s+m[uů]j\s+albert)?\s*[:=]?\s*(\d{1,4}[,.]\d{2})\s*(?:Kč)?",
    re.I,
)
NO_APP_PRICE_RE = re.compile(
    r"cena\s+bez\s+aplikace\s*[:=]?\s*(\d{1,4}[,.]\d{2})\s*(?:Kč)?",
    re.I,
)
REGULAR_PRICE_RE = re.compile(
    r"(?:běžná|původní)\s+cena\s*[:=]?\s*(\d{1,4}[,.]\d{2})\s*(?:Kč)?",
    re.I,
)
UNIT_PAIR_RE = re.compile(
    r"(?P<unit>100\s*(?:g|ml)|1\s*(?:kg|l|ks))\s*=\s*"
    r"(?P<without>\d{1,4}[,.]\d{2})\s*(?:Kč)?\s*bez\s+aplikace\s*/\s*"
    r"(?P<with>\d{1,4}[,.]\d{2})\s*(?:Kč)?\s*aplikace",
    re.I,
)
PACKAGE_RE = re.compile(r"(?<![\d.,])(\d+(?:[,.]\d+)?)\s*(kg|g|l|ml|ks)\b", re.I)
DATE_RANGE_RE = re.compile(
    r"(?:od\s+(?:[a-zá-ž]+\s+)?)?"
    r"(?P<d1>\d{1,2})\.\s*(?P<m1>\d{1,2})\.\s*(?P<y1>\d{4})?\s*"
    r"(?:www\.albert\.cz\s*)?(?:do|[-–—])\s*(?:[a-zá-ž]+\s+)?"
    r"(?P<d2>\d{1,2})\.\s*(?P<m2>\d{1,2})\.\s*(?P<y2>\d{4})?",
    re.I,
)
COMPACT_DATE_RANGE_RE = re.compile(
    r"(?P<d1>\d{1,2})\.\s*[-–—]\s*(?P<d2>\d{1,2})\.\s*"
    r"(?P<m2>\d{1,2})\.\s*(?P<year>\d{4})",
    re.I,
)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


class AlbertLinkParser(HTMLParser):
    """Collect flyer PDF URLs and links to Albert's online leaflet viewer."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.resources: list[dict] = []
        self._current: dict | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "a" and values.get("href"):
            self._current = {
                "url": values["href"],
                "label": values.get("aria-label") or values.get("title") or "",
            }
        for key in ("href", "src", "data-url", "data-pdf-url", "content"):
            value = values.get(key)
            if value and (".pdf" in value.casefold() or "_akcni_letak" in value.casefold()):
                self.resources.append({"url": value, "label": values.get("title") or ""})

    def handle_data(self, data):
        if self._current is not None:
            self._current["label"] += " " + data

    def handle_endtag(self, tag):
        if tag == "a" and self._current is not None:
            self._current["label"] = re.sub(r"\s+", " ", self._current["label"]).strip()
            self.resources.append(self._current)
            self._current = None


def _fetch(url: str, timeout: int = 30) -> tuple[bytes, str, int]:
    request = Request(url, headers={"User-Agent": "MarthasDealTracker/0.4.20 (personal price tracker)"})
    with urlopen(request, timeout=timeout) as response:
        return (
            response.read(),
            response.headers.get("Content-Type", ""),
            getattr(response, "status", 200),
        )


def _decode_url(value: str) -> str:
    value = unescape(value.strip().strip("\"'"))
    value = value.replace(r"\/", "/")
    return value.strip()


def _is_albert_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").casefold()
    return parsed.scheme == "https" and (host == "albert.cz" or host.endswith(".albert.cz"))


def _is_flyer_pdf(url: str) -> bool:
    return _is_albert_url(url) and urlparse(url).path.casefold().endswith(".pdf")


def _is_viewer_url(url: str) -> bool:
    parsed = urlparse(url)
    return (
        _is_albert_url(url)
        and (parsed.hostname or "").casefold() == "letaky.albert.cz"
        and "_akcni_letak" in parsed.path.casefold()
    )


def _resources_from_html(page_url: str, html: str) -> list[dict]:
    parser = AlbertLinkParser()
    parser.feed(html)
    resources = list(parser.resources)
    # Links can be embedded in page configuration as escaped JSON strings.
    embedded = re.findall(r"""["']([^"'<> \t]+(?:\.pdf|_akcni_letak)(?:\?[^"'<> \t]*)?)["']""", html, re.I)
    for value in embedded:
        resources.append({"url": value, "label": ""})
    result = []
    seen = set()
    for resource in resources:
        target = urljoin(page_url, _decode_url(resource["url"]))
        if (_is_flyer_pdf(target) or _is_viewer_url(target)) and target not in seen:
            seen.add(target)
            result.append({"url": target, "label": resource.get("label") or ""})
    return result


def _discover_flyers() -> tuple[list[dict], list[dict]]:
    """Discover official PDF flyers, including PDFs embedded in online viewer pages."""
    raw, _, _ = _fetch(SOURCE_URL)
    html = raw.decode("utf-8", errors="replace")
    resources = _resources_from_html(SOURCE_URL, html)

    flyers: list[dict] = []
    viewer_pages: list[dict] = []
    seen_pdfs: set[str] = set()
    seen_viewers: set[str] = set()

    def add_resources(items: list[dict], parent_label: str = ""):
        for item in items:
            url = item["url"]
            label = item.get("label") or parent_label or "Albert leták"
            if _is_flyer_pdf(url) and url not in seen_pdfs:
                seen_pdfs.add(url)
                flyers.append({"url": url, "label": label})
            elif _is_viewer_url(url) and url not in seen_viewers:
                seen_viewers.add(url)
                viewer_pages.append({"url": url, "label": label})

    add_resources(resources)
    viewer_diagnostics = []
    # The current Albert landing page also links to HTML leaflet viewers.
    # Inspect their page source for the official PDF download URL.
    for viewer in viewer_pages[:12]:
        diagnostic = {
            "label": viewer["label"],
            "url": viewer["url"],
            "source_type": "online_viewer",
            "status": "pending",
        }
        try:
            viewer_raw, content_type, http_status = _fetch(viewer["url"])
            diagnostic.update({
                "http_status": http_status,
                "content_type": content_type or None,
                "size_bytes": len(viewer_raw),
            })
            viewer_html = viewer_raw.decode("utf-8", errors="replace")
            before = len(flyers)
            add_resources(_resources_from_html(viewer["url"], viewer_html), viewer["label"])
            diagnostic["status"] = "pdf_found" if len(flyers) > before else "viewer_without_pdf_link"
        except Exception as exc:
            diagnostic.update({"status": "failed", "error_type": type(exc).__name__, "error": str(exc)[:300]})
        viewer_diagnostics.append(diagnostic)

    return flyers[:12], viewer_diagnostics


def _matches(product, text: str) -> bool:
    haystack = normalize(text).split()
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    synonyms = [
        normalize(item)
        for item in (product.synonyms or "").split(",")
        if item.strip()
    ]
    return bool(terms) and (
        sum(term in haystack for term in terms) >= min(2, len(terms))
        or any(item and item in " ".join(haystack) for item in synonyms)
    )


def _extract_pdf_text(pdf_bytes: bytes) -> list[tuple[int, str]]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        if text.strip():
            pages.append((page_number, re.sub(r"[ \t]+", " ", text)))
    return pages


def _parse_dates(text: str):
    """Parse common Albert validity ranges, including Czech weekday declensions."""
    text = text.replace("\u00a0", " ")
    match = DATE_RANGE_RE.search(text)
    if match:
        groups = match.groupdict()
        day1, month1 = int(groups["d1"]), int(groups["m1"])
        day2, month2 = int(groups["d2"]), int(groups["m2"])
        year1 = int(groups["y1"]) if groups["y1"] else None
        year2 = int(groups["y2"]) if groups["y2"] else None
    else:
        compact = COMPACT_DATE_RANGE_RE.search(text)
        if not compact:
            return None, None
        groups = compact.groupdict()
        day1, day2 = int(groups["d1"]), int(groups["d2"])
        month1 = month2 = int(groups["m2"])
        year1 = year2 = int(groups["year"])

    year = year2 or year1 or datetime.now(LOCAL_TZ).year
    start_year = year1 or year
    end_year = year2 or year
    if year2 is None and month2 < month1:
        end_year += 1
    try:
        start = datetime(start_year, month1, day1, tzinfo=LOCAL_TZ).replace(tzinfo=None)
        end = datetime(end_year, month2, day2, 23, 59, 59, tzinfo=LOCAL_TZ).replace(tzinfo=None)
    except ValueError:
        return None, None
    return start, end


def _date_from_match(match, reference: datetime | None, end_of_day: bool = False):
    day, month = int(match.group(1)), int(match.group(2))
    year = int(match.group(3)) if match.group(3) else (reference.year if reference else datetime.now(LOCAL_TZ).year)
    try:
        return datetime(year, month, day, 23 if end_of_day else 0, 59 if end_of_day else 0, 59 if end_of_day else 0)
    except ValueError:
        return None


def _parse_page_validity(page_text: str, flyer_start, flyer_end):
    """Prefer a clearly printed page-specific period over the general flyer range."""
    page_dates = _parse_dates(page_text)
    if page_dates != (None, None):
        return page_dates

    end_match = re.search(
        r"\b(?:akce\s+)?platí\s+do\s+(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})?",
        page_text,
        re.I,
    )
    if end_match:
        end = _date_from_match(end_match, flyer_start or flyer_end, end_of_day=True)
        if end:
            return flyer_start, end

    start_match = re.search(
        r"\b(?:akce\s+)?platí\s+od\s+(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})?",
        page_text,
        re.I,
    )
    if start_match:
        start = _date_from_match(start_match, flyer_start or flyer_end)
        if start:
            return start, flyer_end

    return flyer_start, flyer_end


def _validity_label(valid_from, valid_to, now: datetime | None = None) -> str:
    if valid_from is None or valid_to is None:
        return "Platnost neověřena"
    now = now or datetime.now(LOCAL_TZ).replace(tzinfo=None)
    if valid_to < now:
        return "Ukončená nabídka"
    if valid_from > now:
        return "Připravovaná nabídka"
    return "Platnost aktuálního letáku"


def _product_blocks(page_text: str, product, window_before: int = 2, window_after: int = 8) -> list[str]:
    """Build bounded product snippets around product-name anchors in PDF text order."""
    lines = [re.sub(r"\s+", " ", item).strip() for item in page_text.splitlines()]
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    if not terms:
        return []
    anchor = terms[0]
    blocks = []
    for index, line in enumerate(lines):
        if anchor not in normalize(line).split():
            continue
        start = max(0, index - window_before)
        end = min(len(lines), index + window_after + 1)
        block = " ".join(item for item in lines[start:end] if item)
        if _matches(product, block):
            blocks.append(block)
    return list(dict.fromkeys(blocks))


def _package_factor(block: str, unit: str, unit_span: tuple[int, int]) -> float | None:
    package_matches = []
    for match in PACKAGE_RE.finditer(block):
        if match.start() < unit_span[1] and match.end() > unit_span[0]:
            continue
        package_matches.append(match)
    if len(package_matches) != 1:
        return None

    amount = float(package_matches[0].group(1).replace(",", "."))
    package_unit = package_matches[0].group(2).casefold()
    reference_unit = re.sub(r"\s+", "", unit.casefold())

    if reference_unit in {"100g", "100ml"}:
        expected = "g" if reference_unit.endswith("g") else "ml"
        if package_unit == expected:
            return amount / 100
        if expected == "g" and package_unit == "kg":
            return amount * 10
        if expected == "ml" and package_unit == "l":
            return amount * 10
        return None

    if reference_unit == "1kg":
        if package_unit == "kg":
            return amount
        if package_unit == "g":
            return amount / 1000
    if reference_unit == "1l":
        if package_unit == "l":
            return amount
        if package_unit == "ml":
            return amount / 1000
    if reference_unit == "1ks" and package_unit == "ks":
        return amount
    return None


def _parse_price_block(block: str) -> dict | None:
    """Parse Albert app/non-app prices without mistaking unit prices for shelf prices."""
    app_prices = [float(value.replace(",", ".")) for value in APP_PRICE_RE.findall(block)]
    no_app_prices = [float(value.replace(",", ".")) for value in NO_APP_PRICE_RE.findall(block)]
    regular_values = [float(value.replace(",", ".")) for value in REGULAR_PRICE_RE.findall(block)]
    regular_price = regular_values[0] if len(regular_values) == 1 else None
    if len(regular_values) > 1:
        return None

    if len(app_prices) == 1 and len(no_app_prices) == 1:
        return {
            "price": no_app_prices[0],
            "regular_price": regular_price,
            "loyalty_price": app_prices[0],
            "loyalty_required": True,
            "loyalty_program": "Můj Albert",
            "price_label": "Cena bez aplikace",
            "price_note": "Oddělené ceny bez aplikace a s aplikací Můj Albert převzaté z popisků letáku.",
        }
    if app_prices or no_app_prices:
        if len(app_prices) > 1 or len(no_app_prices) > 1:
            return None
        if app_prices:
            return {
                "price": app_prices[0],
                "regular_price": regular_price,
                "loyalty_price": None,
                "loyalty_required": True,
                "loyalty_program": "Můj Albert",
                "price_label": "Cena s aplikací Můj Albert",
                "price_note": "Leták uvádí cenu s aplikací; samostatnou cenu bez aplikace se nepodařilo bezpečně určit.",
            }
        return {
            "price": no_app_prices[0],
            "regular_price": regular_price,
            "loyalty_price": None,
            "loyalty_required": False,
            "loyalty_program": None,
            "price_label": "Cena bez aplikace",
            "price_note": "Leták výslovně uvádí cenu bez aplikace.",
        }

    unit_pairs = list(UNIT_PAIR_RE.finditer(block))
    if len(unit_pairs) == 1:
        pair = unit_pairs[0]
        factor = _package_factor(block, pair.group("unit"), pair.span("unit"))
        if factor is None:
            return None
        without = round(float(pair.group("without").replace(",", ".")) * factor, 1)
        with_app = round(float(pair.group("with").replace(",", ".")) * factor, 1)
        return {
            "price": without,
            "regular_price": regular_price,
            "loyalty_price": with_app,
            "loyalty_required": True,
            "loyalty_program": "Můj Albert",
            "price_label": "Cena bez aplikace",
            "price_note": "Obě ceny byly orientačně přepočteny z ceny za měrnou jednotku podle jediné rozpoznané velikosti balení; ověř cenovku v letáku.",
        }
    if len(unit_pairs) > 1:
        return None

    # A regular price is useful only when one separate offer price is explicit.
    regular_matches = list(REGULAR_PRICE_RE.finditer(block))
    prices = list(PRICE_RE.finditer(block))
    if regular_matches:
        regular_spans = {match.span(1) for match in regular_matches}
        sale_prices = [
            float(match.group(1).replace(",", "."))
            for match in prices
            if not any(start <= match.start(1) and match.end(1) <= end for start, end in regular_spans)
        ]
        if len(sale_prices) == 1:
            return {
                "price": sale_prices[0],
                "regular_price": regular_price,
                "loyalty_price": None,
                "loyalty_required": False,
                "loyalty_program": None,
                "price_label": "Akční cena",
                "price_note": "Jedna cena oddělená od výslovně označené běžné nebo původní ceny.",
            }
        return None

    # Never choose between multiple unlabelled amounts (e.g. crossed-out prices).
    if len(prices) != 1:
        return None
    return {
        "price": float(prices[0].group(1).replace(",", ".")),
        "regular_price": None,
        "loyalty_price": None,
        "loyalty_required": False,
        "loyalty_program": None,
        "price_label": "Cena uvedená v letáku",
        "price_note": "V bloku produktu byla nalezena jediná cena; před uložením ověř balení a cenovku.",
    }


def collect_albert(products: list) -> dict:
    flyers, viewer_diagnostics = _discover_flyers()
    candidates = []
    scanned_documents = failed_documents = 0
    diagnostics = list(viewer_diagnostics)

    for flyer in flyers:
        diagnostic = {
            "label": flyer["label"],
            "url": flyer["url"],
            "source_type": "pdf",
            "status": "pending",
        }
        try:
            pdf_bytes, content_type, http_status = _fetch(flyer["url"], timeout=35)
            diagnostic.update({
                "http_status": http_status,
                "content_type": content_type or None,
                "size_bytes": len(pdf_bytes),
            })
            if "pdf" not in content_type.casefold() and not pdf_bytes.startswith(b"%PDF"):
                diagnostic.update({"status": "not_pdf", "error": "Server nevrátil PDF dokument."})
                failed_documents += 1
                diagnostics.append(diagnostic)
                continue

            reader = PdfReader(io.BytesIO(pdf_bytes))
            page_count = len(reader.pages)
            pages = _extract_pdf_text(pdf_bytes)
            text_chars = sum(len(page_text) for _, page_text in pages)
            scanned_documents += 1
            diagnostic.update({
                "status": "scanned" if text_chars else "no_text",
                "page_count": page_count,
                "text_pages": len(pages),
                "text_characters": text_chars,
            })
            if not text_chars:
                diagnostic["error"] = "PDF neobsahuje extrahovatelný text; může jít o obrazový leták."
                diagnostics.append(diagnostic)
                continue

            first_page_text = next((text for number, text in pages if number == 1), "")
            flyer_dates = _parse_dates(first_page_text)
            if flyer_dates == (None, None):
                flyer_dates = _parse_dates("\n".join(text for _, text in pages)[:5000])
            flyer_start, flyer_end = flyer_dates

            for product in products:
                if not product.active:
                    continue
                for page_number, page_text in pages:
                    valid_from, valid_to = _parse_page_validity(page_text, flyer_start, flyer_end)
                    for block in _product_blocks(page_text, product):
                        parsed = _parse_price_block(block)
                        if parsed is None:
                            continue
                        candidates.append({
                            "product_id": product.id,
                            "product_name": product.name,
                            "matched_text": block[:900],
                            **parsed,
                            "valid_from": valid_from,
                            "valid_to": valid_to,
                            "validity_label": _validity_label(valid_from, valid_to),
                            "source_url": flyer["url"],
                            "store": STORE,
                            "flyer_page": page_number,
                            "flyer_label": flyer["label"],
                            "match_type": "pdf_text",
                            "requires_review": True,
                        })
            diagnostics.append(diagnostic)
        except Exception as exc:
            diagnostic.update({
                "status": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            })
            failed_documents += 1
            diagnostics.append(diagnostic)

    unique = {}
    for item in candidates:
        key = (
            item["product_id"], item["price"], item.get("loyalty_price"),
            item["source_url"], item["flyer_page"],
        )
        unique[key] = item

    return {
        "store": STORE,
        "source_url": SOURCE_URL,
        "fetched_at": datetime.now(LOCAL_TZ).isoformat(),
        "discovered_documents": len(flyers),
        "scanned_documents": scanned_documents,
        "failed_documents": failed_documents,
        "matched_count": len(unique),
        "document_diagnostics": diagnostics,
        "offers": list(unique.values()),
        "message": (
            "Návrhy z veřejných letáků Albert. Supermarketové a hypermarketové letáky "
            "mohou mít odlišné nabídky; ověř typ prodejny, cenu, balení a podmínky Můj Albert. "
            "Výsledky se automaticky neukládají."
        ),
    }
