# Martha's Deal Tracker

Personal, self-hosted tracker for promotions on selected Czech supermarket products.

**Supported stores (planned):** Kaufland, BILLA, PENNY and Albert.  
**Market:** Czech Republic.

> Current status: **early development / v0.1.0**. This release focuses on the product catalogue. Automatic flyer collection, offer matching, price history and Home Assistant publishing are not implemented yet.

## Goals

- Maintain a personal watchlist of products (name, brand, package, EAN and aliases).
- Collect publicly available promotions from supported Czech retailers.
- Match offers to watched products and compare prices.
- Keep offer validity dates and price history.
- Expose data through a REST API and MQTT for Home Assistant.
- Run independently of Home Assistant on a small Debian server or Proxmox LXC.

## Planned architecture

- Python + FastAPI backend
- SQLite initially; database layer designed to allow a future migration
- Independent retailer collectors
- Web UI
- MQTT publisher and optional Home Assistant add-on/integration

## Roadmap

| Version | Scope |
|---|---|
| 0.1.x | Product catalogue, REST API and basic web UI |
| 0.2.x | First verified retailer collector and offer storage |
| 0.3.x | Additional retailers and PDF/OCR fallback |
| 0.4.x | Product matching, price comparison and history |
| 0.5.x | MQTT publishing and Home Assistant dashboard |
| 1.0.0 | Stable self-hosted release and deployment documentation |

## Development

Requirements and setup instructions will be added with the first application commit.

## Data sources and responsible use

The project aims to use publicly accessible retailer sources. Availability, regional restrictions and loyalty-card conditions must be represented accurately. Collectors should respect each website's terms, robots policies where applicable, rate limits and technical restrictions. No retailer affiliation is implied.

## Language

The application is intended primarily for Czech users. Documentation may be provided in Czech and English.

## License

No license has been selected yet. Until a license is added, normal copyright applies; please do not assume the code is licensed for redistribution or reuse.
