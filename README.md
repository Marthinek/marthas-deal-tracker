# Martha's Deal Tracker

Personal, self-hosted tracker for promotions on selected Czech supermarket products.

**Supported stores:** Kaufland, BILLA, PENNY and Albert.  
**Market:** Czech Republic.

> Current status: **early development / v0.4.20**. The product catalogue, manual offer entry, multi-store offer comparison and offer history are implemented. Read-only Kaufland, PENNY, Albert and BILLA collector previews are available; automated import and other retailers are not implemented yet.

## Features

- Product watchlist with name, brand, package, EAN and aliases.
- Separate offers for each product and retailer.
- Offer price, optional regular price, separate loyalty price/program, validity dates and source URL.
- Persistent per-store loyalty-program preferences for Můj Albert, Kaufland Card, PENNY karta and BILLA klub; all disabled by default.
- Shared Czech loyalty-wording detection with confidence levels; BILLA PDF matching supports multiline product blocks, slash-separated price continuations even when the loyalty marker is on a separate line, and Czech weekday declensions in flyer validity ranges, separates explicitly labelled BILLA-klub and non-klub prices, deduplicates standalone hits already covered by an overlapping explicit price pair, flags overlapping but different prices for manual review without merging them, prioritizes explicit page-level promotion markers (including `PLATNOST OD`) over general flyer date ranges printed elsewhere on the same page, recovers missing validity dates from official PDF filenames when available, and leaves genuinely undated flyers unverified.
- Current offers shown for every store, sorted by price; lowest current price is highlighted.
- Expired and future offers are retained and can be shown as history.
- REST API and responsive web UI.
- Read-only Kaufland, PENNY, Albert and BILLA offer search previews; suggestions require verification before saving.
- Albert and BILLA collectors read text from public official PDF flyers and leave ambiguous prices for manual review. Albert supports official PDF links and PDF references embedded in online leaflet-viewer pages, reports per-source and per-document diagnostics, parses validity ranges, and separates explicitly labelled Můj Albert and non-app prices. It converts paired unit prices only when one package size is unambiguous. BILLA suggestions display paired non-klub and klub prices side by side when both are detected, and flag possible loyalty conditions.

## Architecture

- Python + FastAPI
- SQLAlchemy + SQLite
- Independent retailer collectors
- MQTT publisher and optional Home Assistant add-on/integration (planned)

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
DEAL_TRACKER_DATA="$PWD/data" uvicorn app.main:app --host 0.0.0.0 --port 8088
```

Open `http://localhost:8088`; interactive API documentation is at `/docs`.

For the systemd deployment, keep the database outside the Git checkout, for example `/var/lib/marthas-deal-tracker`.

## API

- `GET /api/health` – health and application version.
- `GET /api/config` – supported retailers and market.
- `GET /api/settings/loyalty` and `PUT /api/settings/loyalty` – read and update persistent loyalty-program preferences.
- `GET /api/stats` – product and offer counts.
- `GET /api/collectors/kaufland/preview` – fetch public Kaufland listing and return candidate matches without writing to the database.
- `GET /api/collectors/penny/preview` – fetch public PENNY listing and return candidate matches without writing to the database.
- `GET /api/collectors/albert/preview` – scan public Albert flyer PDFs and return text-based candidate matches without writing to the database.
- `GET /api/collectors/billa/preview` – discover and scan public BILLA flyer PDFs, including BILLA klub flyers, without writing to the database; response includes per-document HTTP, PDF and text-extraction diagnostics.
- `GET /api/products` – product catalogue.
- `POST /api/products`, `PUT /api/products/{id}`, `DELETE /api/products/{id}` – catalogue management.
- `GET /api/offers?active=true` – current offers.
- `GET /api/offers?active=false` – expired or not-yet-valid offers.
- `GET /api/offers` – all offers by default; optionally filter with `product_id`.
- `POST /api/offers`, `PUT /api/offers/{id}`, `DELETE /api/offers/{id}` – offer management, including optional loyalty price and program.

An offer belongs to exactly one product and one store. Multiple offers for the same product, including multiple stores, are supported. Deleting a product that has offer history is blocked to protect that history; deactivate the product instead.

## Roadmap

| Version | Scope |
|---|---|
| 0.1.x | Product catalogue, REST API and basic web UI |
| 0.2.x | Offer storage, manual offer management, multi-store comparison and history |
| 0.3.x | Kaufland read-only collector preview |
| 0.4.0 | PENNY read-only collector preview |
| 0.4.1 | Albert PDF flyer preview; candidates require manual verification |
| 0.4.2 | BILLA PDF flyer preview; candidates require manual verification |
| 0.4.3 | BILLA PDF download and text-extraction diagnostics |
| 0.4.4 | Fix decoding and validation of BILLA flyer PDF URLs |
| 0.4.5 | Persistent loyalty-program settings and separate loyalty prices |
| 0.4.6 | Shared Czech loyalty-condition wording detection and confidence labels |
| 0.4.10 | Separate paired BILLA klub/non-klub prices and deduplicate matching flyer candidates |
| 0.4.12 | Deduplicate standalone BILLA price hits already covered by explicit club/non-club pairs from overlapping flyers |
| 0.4.13 | Recover BILLA flyer validity from the official PDF filename when PDF text omits the date range |
| 0.4.14 | Improve BILLA preview price comparison with clearly separated non-klub and BILLA-klub prices |
| 0.4.20 | Improve Albert flyer discovery, PDF diagnostics, validity dates and Můj Albert/non-app price parsing |
| 0.4.x | Further retailer collectors and matching improvements |
| 0.5.x | MQTT publishing and Home Assistant dashboard |
| 1.0.0 | Stable self-hosted release and deployment documentation |

## Data sources and responsible use

The project aims to use publicly accessible retailer sources. Availability, regional restrictions and loyalty-card conditions must be represented accurately. Collectors should respect each website's terms, robots policies where applicable, rate limits and technical restrictions. No retailer affiliation is implied.

## Language

The application is intended primarily for Czech users. Documentation may be provided in Czech and English.

## License

No license has been selected yet. Until a license is added, normal copyright applies; please do not assume the code is licensed for redistribution or reuse.
