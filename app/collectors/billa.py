"""Read-only BILLA CZ flyer collector with conservative line-level price matching."""
from __future__ import annotations

import io
from html import unescape
import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlparse
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from pypdf import PdfReader

SOURCE_URL = "https://www.billa.cz/akcni-letaky"
STORE = "BILLA"
LOCAL_TZ = ZoneInfo("Europe/Prague")
PRICE_RE = re.compile(r"(?<!\d)(\d{1,4}[,.]\d{2})\s*Kč", re.I)
UNIT_PRICE_RE = re.compile(r"100\s*g\s*=\s*(\d{1,4}[,.]\d{2})\s*Kč", re.I)
PACKAGE_RE = re.compile(r"(?<!\d)(\d{2,4})\s*g\b", re.I)
DATE_RE = re.compile(
    r"(?:od\s+[^\d\s]+\s*)?"
    r"(\d{1,2})\.\s*(\d{1,2})\.\s*"
    r"(?:do\s+[^\d\s]+\s*|[-–]\s*)"
    r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})",
    re.I,
)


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
            self.links.append({"href": self._current["href"],
                               "text": re.sub(r"\s+", " ", self._current["text"]).strip()})
            self._current = None


def _fetch(url: str, timeout: int = 25) -> tuple[bytes, str, int]:
    request = Request(url, headers={"User-Agent": "MarthasDealTracker/0.4.4 (personal price tracker)"})
    with urlopen(request, timeout=timeout) as response:
        return response.read(), response.headers.get("Content-Type", ""), getattr(response, "status", 200)


def _decode_url(value: str) -> str:
    value = unescape(value.strip().strip("\"'"))
    value = value.replace(r"\/", "/")
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda match: chr(int(match.group(1), 16)), value)
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda match: chr(int(match.group(1), 16)), value)
    return value.strip()


def _is_billa_page(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.netloc.casefold() in {"www.billa.cz", "billa.cz"}


def _is_flyer_pdf(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.netloc.casefold() == "view.publitas.com" and parsed.path.casefold().endswith(".pdf")


def _discover_flyers() -> list[dict]:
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
        embedded = re.findall(r"""["']([^"']+\.pdf(?:\?[^"']*)?)["']""", page_html, re.I)
        for link in parser.links:
            target = urljoin(page_url, _decode_url(link["href"]))
            if _is_flyer_pdf(target):
                if target not in flyer_urls:
                    flyer_urls.add(target)
                    flyers.append({"url": target, "label": link["text"] or page_label or "BILLA leták"})
            elif _is_billa_page(target) and ("letaky-billa" in target.casefold() or "akcni-letaky" in target.casefold()) and target not in visited_pages and all(item[0] != target for item in queue):
                queue.append((target, link["text"] or page_label))
        for raw_url in embedded:
            target = urljoin(page_url, _decode_url(raw_url))
            if _is_flyer_pdf(target) and target not in flyer_urls:
                flyer_urls.add(target)
                flyers.append({"url": target, "label": page_label or "BILLA leták"})
    return flyers[:12]


def _matches(product, text: str) -> bool:
    haystack = normalize(text).split()
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    synonyms = [normalize(item) for item in (product.synonyms or "").split(",") if item.strip()]
    return bool(terms) and (sum(term in haystack for term in terms) >= min(2, len(terms)) or any(item and item in " ".join(haystack) for item in synonyms))


def _extract_pdf_text(pdf_bytes: bytes) -> list[tuple[int, str]]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [(number, re.sub(r"[ \t]+", " ", page.extract_text() or ""))
            for number, page in enumerate(reader.pages, start=1) if (page.extract_text() or "").strip()]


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


def _parse_flyer_dates(text: str, flyer_url: str):
    """Use PDF text dates first, then the official flyer filename as a fallback.

    BILLA's PDF text extraction occasionally omits the validity header. The
    download URL still carries the original PDF filename in the
    response-content-disposition query parameter, often URL-encoded twice.
    """
    dates = _parse_dates(text)
    if dates != (None, None):
        return dates

    decoded_url = unquote(unquote(flyer_url))
    return _parse_dates(decoded_url)



def _parse_page_validity(page_text: str, flyer_start, flyer_end):
    """Prefer explicit page promotion markers over general flyer date ranges."""
    normalized = normalize(page_text)
    reference = flyer_start or flyer_end
    year = reference.year if reference else datetime.now(LOCAL_TZ).year

    # Product-specific labels can be printed in separate PDF text blocks,
    # including below the product grid. Search the whole page before any
    # generic date range can take precedence.
    one_day = re.search(r"\bsuper\s+streda\s+(\d{1,2})\s+(\d{1,2})\b", normalized)
    if one_day:
        day, month = map(int, one_day.groups())
        try:
            date = datetime(year, month, day)
        except ValueError:
            return flyer_start, flyer_end
        return date, date.replace(hour=23, minute=59, second=59)

    start_match = re.search(r"\bplatnost\s+od\s+(\d{1,2})\s+(\d{1,2})\b", normalized)
    if start_match:
        day, month = map(int, start_match.groups())
        try:
            start = datetime(year, month, day)
        except ValueError:
            return flyer_start, flyer_end
        if flyer_end and start > flyer_end and month == 1:
            start = start.replace(year=flyer_end.year + 1)
        return start, flyer_end

    page_dates = _parse_dates(page_text)
    if page_dates != (None, None):
        return page_dates
    return flyer_start, flyer_end


def _prices_for_product_block(line: str) -> dict | None:
    """Parse pack prices and associate each amount with its nearby club wording."""
    units = list(UNIT_PRICE_RE.finditer(line))
    packages = [
        match for match in PACKAGE_RE.finditer(line)
        if not any(unit.start() <= match.start() and match.end() <= unit.end()
                   for unit in units)
    ]

    if units:
        if len(packages) != 1 or int(packages[0].group(1)) < 25:
            return None
        grams = int(packages[0].group(1))
        amounts = list(PRICE_RE.finditer(line))
        if not 1 <= len(amounts) <= 2:
            return None
        variants = []
        for index, amount in enumerate(amounts):
            next_start = amounts[index + 1].start() if index + 1 < len(amounts) else len(line)
            label = normalize(line[amount.end():next_start])
            is_loyalty = bool(re.search(r"\bs\s+(?:billa\s+)?klubem?\b", label))
            is_without_loyalty = bool(re.search(r"\bbez\s+(?:billa\s+)?klubu\b", label))
            if len(amounts) > 1 and is_loyalty == is_without_loyalty:
                return None
            if len(amounts) == 1 and is_loyalty and is_without_loyalty:
                return None
            unit_price = float(amount.group(1).replace(",", "."))
            variants.append({
                "price": round(unit_price * grams / 100, 2),
                "loyalty": is_loyalty,
                "without_loyalty": is_without_loyalty,
            })

        if len(variants) == 2:
            loyalty = [item["price"] for item in variants if item["loyalty"]]
            standard = [item["price"] for item in variants if not item["loyalty"]]
            if len(loyalty) != 1 or len(standard) != 1:
                return None
            return {
                "price": standard[0],
                "regular_price": None,
                "loyalty_price": loyalty[0],
                "loyalty_required": True,
                "price_label": "Cena bez BILLA klubu",
                "price_note": "Cena bez klubu a samostatná cena s BILLA klubem; obě přepočtené z ceny za 100 g podle uvedené gramáže.",
            }

        item = variants[0]
        return {
            "price": item["price"],
            "regular_price": None,
            "loyalty_price": None,
            "loyalty_required": item["loyalty"],
            "price_label": ("Cena s BILLA klubem" if item["loyalty"] else
                            "Cena bez BILLA klubu" if item["without_loyalty"] else
                            "Cena z letáku – podmínka neurčena"),
            "price_note": "Cena přepočtená z ceny za 100 g podle uvedené gramáže.",
        }

    # Reject unit-price expressions (including per-kg prices) unless the
    # supported 100 g conversion path above handled them with an explicit pack size.
    if re.search(r"\b\d+(?:[.,]\d+)?\s*(?:g|kg|ml|l)\s*=", line, re.I):
        return None
    prices = [float(value.replace(",", ".")) for value in PRICE_RE.findall(line)]
    if len(prices) != 1:
        return None
    return {
        "price": prices[0],
        "regular_price": None,
        "loyalty_price": None,
        "loyalty_required": False,
        "price_label": "Cena uvedená v letáku",
        "price_note": "Jedna cena uvedená přímo v bloku produktu; ověřit v letáku.",
    }


def _price_for_product_line(line: str) -> tuple[float, str] | None:
    """Backward-compatible single-price helper used by focused parser tests."""
    parsed = _prices_for_product_block(line)
    if parsed is None:
        return None
    return parsed["price"], parsed["price_note"]


def _product_blocks(page_text: str, product, max_lines: int = 10) -> list[str]:
    """Build conservative product blocks, following explicit slash-price continuations."""
    lines = [re.sub(r"\s+", " ", item).strip() for item in page_text.splitlines()]
    terms = [term for term in normalize(product.name).split() if len(term) > 2]
    if not terms:
        return []

    anchor = terms[0]
    blocks = []
    for index, line in enumerate(lines):
        if anchor not in normalize(line).split():
            continue
        block_lines = []
        window = lines[index:index + max_lines]
        for offset, candidate in enumerate(window):
            if block_lines and anchor in normalize(candidate).split():
                break
            if not candidate:
                continue
            block_lines.append(candidate)

            if not PRICE_RE.search(candidate):
                continue
            if candidate.rstrip().endswith(("/", "／")):
                continue

            # Some BILLA PDFs extract the slash/condition on its own line:
            # "100 g = 64,95 Kč" / "s Klubem/" / "134,95 Kč bez Klubu".
            # Continue only for this explicit loyalty-price marker, not for
            # an arbitrary following product or price.
            next_line = next((item for item in window[offset + 1:] if item), "")
            next_normalized = normalize(next_line)
            split_loyalty_marker = (
                next_line.rstrip().endswith(("/", "／"))
                and bool(re.fullmatch(
                    r"(?:s\s+(?:billa\s+)?klubem?|bez\s+(?:billa\s+)?klubu)",
                    next_normalized,
                ))
            )
            if not split_loyalty_marker:
                break

        block = " ".join(block_lines)
        if _matches(product, block):
            blocks.append(block)
    return list(dict.fromkeys(blocks))


def _validity_label(valid_from, valid_to, now: datetime | None = None) -> str:
    """Describe flyer validity without treating missing dates as current."""
    if valid_from is None or valid_to is None:
        return "Platnost neověřena"
    now = now or datetime.now(LOCAL_TZ).replace(tzinfo=None)
    if valid_to < now:
        return "Ukončená nabídka"
    if valid_from > now:
        return "Připravovaná nabídka"
    return "Platnost aktuálního letáku"


def _candidate_periods_overlap(left: dict, right: dict) -> bool:
    left_start, left_end = left.get("valid_from"), left.get("valid_to")
    right_start, right_end = right.get("valid_from"), right.get("valid_to")
    if left_start is None or left_end is None or right_start is None or right_end is None:
        return left_start == right_start and left_end == right_end
    return left_start <= right_end and right_start <= left_end


def _is_unlabelled_price_variant(single: dict, paired: dict) -> bool:
    """Identify a standalone price already represented by a verified club-price pair."""
    if single.get("loyalty_required") or single.get("loyalty_price") is not None:
        return False
    if paired.get("loyalty_required") is not True or paired.get("loyalty_price") is None:
        return False
    return single.get("price") in {paired.get("price"), paired.get("loyalty_price")}


def _deduplicate_candidates(candidates: list[dict]) -> list[dict]:
    """Merge duplicate flyer hits, including standalone prices covered by an explicit pair.

    Explicit BILLA-club/non-club pairs take precedence over an otherwise identical
    unlabelled single-price hit from an overlapping flyer. The standalone source is
    retained, but it does not become a second offer.
    """
    unique: list[dict] = []
    # Keep the richer, explicitly labelled pair before standalone price hits.
    ordered = sorted(
        candidates,
        key=lambda item: bool(item.get("loyalty_required") and item.get("loyalty_price") is not None),
        reverse=True,
    )
    for item in ordered:
        duplicate = None
        for existing in unique:
            same_product_store = (
                existing["product_id"] == item["product_id"]
                and existing["store"] == item["store"]
            )
            if not same_product_store or not _candidate_periods_overlap(existing, item):
                continue
            same_offer = (
                existing["price"] == item["price"]
                and existing.get("regular_price") == item.get("regular_price")
                and existing.get("loyalty_price") == item.get("loyalty_price")
            )
            covered_variant = (
                _is_unlabelled_price_variant(item, existing)
                or _is_unlabelled_price_variant(existing, item)
            )
            if same_offer or covered_variant:
                duplicate = existing
                break

        source = {
            "source_url": item["source_url"],
            "flyer_page": item["flyer_page"],
            "flyer_label": item["flyer_label"],
        }
        if duplicate is None:
            item["sources"] = [source]
            unique.append(item)
            continue

        if source not in duplicate["sources"]:
            duplicate["sources"].append(source)
        starts = [value for value in (duplicate.get("valid_from"), item.get("valid_from")) if value is not None]
        ends = [value for value in (duplicate.get("valid_to"), item.get("valid_to")) if value is not None]
        if starts:
            duplicate["valid_from"] = min(starts)
        if ends:
            duplicate["valid_to"] = max(ends)
        duplicate["validity_label"] = _validity_label(
            duplicate.get("valid_from"), duplicate.get("valid_to")
        )
    return unique


def _conflict_details(conflicts: list[dict]) -> list[dict]:
    """Expose the other candidate's price and exact flyer location for review."""
    return [
        {
            "price": other.get("price"),
            "loyalty_price": other.get("loyalty_price"),
            "price_label": other.get("price_label"),
            "flyer_label": other.get("flyer_label"),
            "flyer_page": other.get("flyer_page"),
            "source_url": other.get("source_url"),
            "matched_text": other.get("matched_text", ""),
        }
        for other in conflicts
    ]


def collect_billa(products: list) -> dict:
    flyers = _discover_flyers()
    candidates = []
    scanned_documents = failed_documents = 0
    document_diagnostics = []
    for flyer in flyers:
        diagnostic = {"label": flyer["label"], "url": flyer["url"], "status": "pending"}
        try:
            pdf_bytes, content_type, http_status = _fetch(flyer["url"], timeout=35)
            diagnostic.update({"http_status": http_status, "content_type": content_type or None, "size_bytes": len(pdf_bytes)})
            if "pdf" not in content_type.casefold() and not pdf_bytes.startswith(b"%PDF"):
                diagnostic.update({"status": "not_pdf", "error": "Server nevrátil PDF dokument."})
                failed_documents += 1
                document_diagnostics.append(diagnostic)
                continue
            pages = _extract_pdf_text(pdf_bytes)
            scanned_documents += 1
            text_chars = sum(len(text) for _, text in pages)
            diagnostic.update({"status": "scanned" if text_chars else "no_text",
                               "page_count": len(PdfReader(io.BytesIO(pdf_bytes)).pages),
                               "text_pages": len(pages), "text_characters": text_chars})
            if not text_chars:
                diagnostic["error"] = "PDF neobsahuje extrahovatelný text; může jít o obrazový leták."
        except Exception as exc:
            failed_documents += 1
            diagnostic.update({"status": "failed", "error_type": type(exc).__name__,
                               "error": str(exc)[:300] or "Neznámá chyba při načítání nebo parsování PDF."})
            document_diagnostics.append(diagnostic)
            continue
        document_diagnostics.append(diagnostic)
        all_text = " ".join(text for _, text in pages)
        valid_from, valid_to = _parse_flyer_dates(all_text, flyer["url"])
        for product in products:
            if not product.active:
                continue
            for page_number, page_text in pages:
                page_valid_from, page_valid_to = _parse_page_validity(
                    page_text, valid_from, valid_to
                )
                for block in _product_blocks(page_text, product):
                    parsed = _prices_for_product_block(block)
                    if parsed is None:
                        continue
                    candidates.append({
                        "product_id": product.id, "product_name": product.name,
                        "matched_text": block[:700],
                        **parsed,
                        "valid_from": page_valid_from, "valid_to": page_valid_to,
                        "validity_label": _validity_label(page_valid_from, page_valid_to),
                        "source_url": flyer["url"], "store": STORE, "flyer_page": page_number,
                        "flyer_label": flyer["label"],
                        "loyalty_program": "BILLA klub" if parsed["loyalty_required"] else None,
                        "match_type": "pdf_text", "requires_review": True,
                        "price_note": parsed["price_note"] + " Automatický návrh; před uložením ověř cenu, klubovou podmínku a platnost."
                    })
    unique = _deduplicate_candidates(candidates)
    # Keep genuinely different prices visible, but flag overlapping candidates
    # for the same product and retailer for manual review.
    for index, item in enumerate(unique):
        conflicts = [other for other_index, other in enumerate(unique)
                     if index != other_index
                     and item["product_id"] == other["product_id"]
                     and item["store"] == other["store"]
                     and _candidate_periods_overlap(item, other)]
        if conflicts:
            item["possible_price_conflict"] = True
            item["conflict_note"] = (
                "Ve stejném období byl nalezen další cenový údaj pro tento produkt. "
                "Může jít o jinou variantu nebo chybnou shodu; nabídky nebyly sloučeny."
            )
            item["conflict_details"] = _conflict_details(conflicts)
    return {
        "store": STORE, "source_url": SOURCE_URL, "fetched_at": datetime.now(LOCAL_TZ).isoformat(),
        "scanned_documents": scanned_documents, "failed_documents": failed_documents,
        "discovered_documents": len(flyers), "document_diagnostics": document_diagnostics,
        "matched_count": len(unique), "offers": unique,
        "message": ("Návrhy z veřejných PDF letáků BILLA. Ceny za 100 g se přepočítávají pouze při "
                    "jednoznačně uvedené gramáži produktu; ostatní nejednoznačné shody se vynechávají. "
                    "Ověř prodejnu, cenu, balení, platnost a podmínky BILLA klubu. Výsledky se automaticky neukládají.")
    }
