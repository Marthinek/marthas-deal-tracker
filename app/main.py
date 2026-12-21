from contextlib import asynccontextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
import re

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .database import Base, engine, get_db
from .models import LoyaltyProgramSetting, Offer, Product
from .collectors.kaufland import collect_kaufland
from .collectors.penny import collect_penny
from .collectors.albert import collect_albert
from .collectors.billa import collect_billa
from .collectors.loyalty import detect_loyalty_condition

STORES = ["Kaufland", "BILLA", "PENNY", "Albert"]
LOYALTY_PROGRAMS = {
    "Albert": "Můj Albert",
    "Kaufland": "Kaufland Card",
    "PENNY": "PENNY karta",
    "BILLA": "BILLA klub",
}
LOYALTY_MARKERS = {
    "Albert": re.compile(r"m[uů]j\s+albert|albert\s+aplikac|v\s+aplikaci\s+albert", re.I),
    "Kaufland": re.compile(r"kaufland\s*card|s\s+kartou\s+kaufland", re.I),
    "PENNY": re.compile(r"penny\s+karta|penny\s+aplikac|s\s+kartou\s+penny", re.I),
    "BILLA": re.compile(r"billa\s*klub|klubov[áa]\s+cena|s\s+billa\s+klub", re.I),
}
LOCAL_TZ = ZoneInfo("Europe/Prague")


def offer_status(offer: Offer, now: datetime | None = None) -> str:
    """Classify an offer using Czech local time; naive DB dates are local dates."""
    now = now or datetime.now(timezone.utc)
    start = offer.valid_from
    end = offer.valid_to
    if start and start.tzinfo is None:
        start = start.replace(tzinfo=LOCAL_TZ)
    if end and end.tzinfo is None:
        end = end.replace(tzinfo=LOCAL_TZ)
    if start and start > now:
        return "upcoming"
    if end and end < now:
        return "expired"
    return "current"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Additive SQLite migration: preserve all existing offer history.
    with engine.begin() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(offers)")}
        if "loyalty_price" not in columns:
            connection.exec_driver_sql("ALTER TABLE offers ADD COLUMN loyalty_price FLOAT")
        if "loyalty_program" not in columns:
            connection.exec_driver_sql("ALTER TABLE offers ADD COLUMN loyalty_program VARCHAR(80)")
    with Session(engine) as session:
        for store in STORES:
            if session.get(LoyaltyProgramSetting, store) is None:
                session.add(LoyaltyProgramSetting(store=store, enabled=False))
        session.commit()
    yield


app = FastAPI(title="Martha's Deal Tracker", version="0.4.6", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    brand: str | None = Field(default=None, max_length=120)
    package: str | None = Field(default=None, max_length=100)
    ean: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=100)
    synonyms: str | None = None
    notes: str | None = None
    active: bool = True


class ProductOut(ProductIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


class OfferIn(BaseModel):
    product_id: int
    store: str
    price: float = Field(gt=0, le=1000000)
    regular_price: float | None = Field(default=None, gt=0, le=1000000)
    loyalty_price: float | None = Field(default=None, gt=0, le=1000000)
    loyalty_program: str | None = Field(default=None, max_length=80)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    source_url: str | None = Field(default=None, max_length=2000)

    @field_validator("store")
    @classmethod
    def validate_store(cls, value: str) -> str:
        normalized = value.strip()
        match = next((store for store in STORES if store.casefold() == normalized.casefold()), None)
        if not match:
            raise ValueError("Nepodporovaný obchod.")
        return match

    @field_validator("source_url")
    @classmethod
    def validate_source_url(cls, value: str | None) -> str | None:
        if value and not value.startswith(("https://", "http://")):
            raise ValueError("Zdrojový odkaz musí začínat http:// nebo https://.")
        return value


class OfferOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    product_id: int
    product_name: str
    product_brand: str | None
    product_package: str | None
    product_ean: str | None
    store: str
    price: float
    regular_price: float | None
    loyalty_price: float | None
    loyalty_program: str | None
    valid_from: datetime | None
    valid_to: datetime | None
    source_url: str | None
    imported_at: datetime
    status: str
    is_active: bool
    discount_percent: float | None


def offer_to_dict(offer: Offer) -> dict:
    status = offer_status(offer)
    discount = None
    if offer.regular_price and offer.regular_price > offer.price:
        discount = round((1 - offer.price / offer.regular_price) * 100, 1)
    return {
        "id": offer.id,
        "product_id": offer.product_id,
        "product_name": offer.product.name,
        "product_brand": offer.product.brand,
        "product_package": offer.product.package,
        "product_ean": offer.product.ean,
        "store": offer.store,
        "price": offer.price,
        "regular_price": offer.regular_price,
        "loyalty_price": offer.loyalty_price,
        "loyalty_program": offer.loyalty_program,
        "valid_from": offer.valid_from,
        "valid_to": offer.valid_to,
        "source_url": offer.source_url,
        "imported_at": offer.imported_at,
        "status": status,
        "is_active": status == "current",
        "discount_percent": discount,
    }


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}


@app.get("/api/config")
def config():
    return {"stores": STORES, "country_scope": "CZ", "version": app.version}


@app.get("/api/settings/loyalty")
def get_loyalty_settings(db: Session = Depends(get_db)):
    settings = {item.store: item.enabled for item in db.scalars(select(LoyaltyProgramSetting)).all()}
    return {"programs": [
        {"store": store, "name": LOYALTY_PROGRAMS[store], "enabled": settings.get(store, False)}
        for store in STORES
    ]}


class LoyaltySettingsIn(BaseModel):
    programs: dict[str, bool]


@app.put("/api/settings/loyalty")
def update_loyalty_settings(payload: LoyaltySettingsIn, db: Session = Depends(get_db)):
    unknown = set(payload.programs) - set(STORES)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Neznámé obchody: {', '.join(sorted(unknown))}")
    for store, enabled in payload.programs.items():
        setting = db.get(LoyaltyProgramSetting, store)
        if setting is None:
            db.add(LoyaltyProgramSetting(store=store, enabled=enabled))
        else:
            setting.enabled = enabled
    db.commit()
    return get_loyalty_settings(db)


def decorate_collector_result(result: dict, store: str, db: Session) -> dict:
    setting = db.get(LoyaltyProgramSetting, store)
    enabled = bool(setting.enabled) if setting else False
    for offer in result.get("offers", []):
        text = " ".join(
            str(offer.get(key) or "")
            for key in ("matched_text", "price_note", "flyer_label")
        )
        detection = detect_loyalty_condition(store, text)
        # Preserve positive signals emitted by an individual collector.
        if offer.get("loyalty_required") and not detection["loyalty_required"]:
            detection.update({
                "loyalty_required": True,
                "loyalty_program": offer.get("loyalty_program") or LOYALTY_PROGRAMS[store],
                "loyalty_confidence": "medium",
                "loyalty_matched_phrase": "collector signal",
            })
        offer.update(detection)
        offer["loyalty_enabled"] = enabled
        if offer["loyalty_required"]:
            offer["loyalty_status"] = "available" if enabled else "conditional"
            offer["loyalty_status_label"] = (
                f"Dostupné – používáš {offer['loyalty_program']}" if enabled
                else f"Podmíněná cena – vyžaduje {offer['loyalty_program']}"
            )
        else:
            offer["loyalty_status"] = "not_required"
            offer["loyalty_status_label"] = "Bez zjištěné podmínky věrnostního programu"
    return result

@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    total = db.scalar(select(func.count(Product.id))) or 0
    active = db.scalar(select(func.count(Product.id)).where(Product.active.is_(True))) or 0
    offers = db.scalar(select(func.count(Offer.id))) or 0
    offer_rows = list(db.scalars(select(Offer)).all())
    statuses = [offer_status(offer) for offer in offer_rows]
    return {
        "products": total,
        "active_products": active,
        "offers": offers,
        "current_offers": statuses.count("current"),
        "upcoming_offers": statuses.count("upcoming"),
        "expired_offers": statuses.count("expired"),
    }


@app.get("/api/collectors/kaufland/preview")
def preview_kaufland(db: Session = Depends(get_db)):
    """Fetch public Kaufland listings and return suggestions without changing the database."""
    products = list(db.scalars(select(Product).where(Product.active.is_(True))).all())
    try:
        return decorate_collector_result(collect_kaufland(products), "Kaufland", db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nepodařilo se načíst nabídky Kauflandu: {exc}") from exc


@app.get("/api/collectors/penny/preview")
def preview_penny(db: Session = Depends(get_db)):
    """Fetch public PENNY listings and return suggestions without changing the database."""
    products = list(db.scalars(select(Product).where(Product.active.is_(True))).all())
    try:
        return decorate_collector_result(collect_penny(products), "PENNY", db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nepodařilo se načíst nabídky PENNY: {exc}") from exc


@app.get("/api/collectors/albert/preview")
def preview_albert(db: Session = Depends(get_db)):
    """Fetch public Albert flyer PDFs and return suggestions without changing the database."""
    products = list(db.scalars(select(Product).where(Product.active.is_(True))).all())
    try:
        return decorate_collector_result(collect_albert(products), "Albert", db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nepodařilo se načíst nabídky Albertu: {exc}") from exc


@app.get("/api/collectors/billa/preview")
def preview_billa(db: Session = Depends(get_db)):
    """Fetch public BILLA flyer PDFs and return suggestions without changing the database."""
    products = list(db.scalars(select(Product).where(Product.active.is_(True))).all())
    try:
        return decorate_collector_result(collect_billa(products), "BILLA", db)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Nepodařilo se načíst nabídky BILLA: {exc}") from exc


@app.get("/api/products", response_model=list[ProductOut])
def list_products(q: str | None = None, active: bool | None = None, db: Session = Depends(get_db)):
    stmt = select(Product).order_by(Product.name.collate("NOCASE"))
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(Product.name.ilike(term), Product.brand.ilike(term), Product.synonyms.ilike(term)))
    if active is not None:
        stmt = stmt.where(Product.active == active)
    return list(db.scalars(stmt).all())


@app.post("/api/products", response_model=ProductOut, status_code=201)
def create_product(payload: ProductIn, db: Session = Depends(get_db)):
    if payload.ean:
        existing = db.scalar(select(Product).where(Product.ean == payload.ean))
        if existing:
            raise HTTPException(status_code=409, detail="Produkt s tímto EAN už existuje.")
    product = Product(**payload.model_dump())
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@app.put("/api/products/{product_id}", response_model=ProductOut)
def update_product(product_id: int, payload: ProductIn, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Produkt nebyl nalezen.")
    if payload.ean:
        duplicate = db.scalar(select(Product).where(Product.ean == payload.ean, Product.id != product_id))
        if duplicate:
            raise HTTPException(status_code=409, detail="Tento EAN už má přiřazený jiný produkt.")
    for key, value in payload.model_dump().items():
        setattr(product, key, value)
    db.commit()
    db.refresh(product)
    return product


@app.delete("/api/products/{product_id}", status_code=204)
def delete_product(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Produkt nebyl nalezen.")
    if db.scalar(select(func.count(Offer.id)).where(Offer.product_id == product_id)):
        raise HTTPException(status_code=409, detail="Produkt má cenovou historii. Nejprve pozastav jeho sledování; nabídky zůstávají zachované.")
    db.delete(product)
    db.commit()


@app.get("/api/offers", response_model=list[OfferOut])
def list_offers(
    active: bool | None = Query(default=None, description="True = pouze právě platné nabídky; false = historické/neplatné; vynecháno = všechny."),
    product_id: int | None = None,
    db: Session = Depends(get_db),
):
    stmt = select(Offer).join(Product).order_by(Offer.price.asc(), Offer.store.asc())
    if product_id is not None:
        stmt = stmt.where(Offer.product_id == product_id)
    offers = list(db.scalars(stmt).all())
    result = [offer_to_dict(offer) for offer in offers]
    if active is not None:
        result = [item for item in result if item["is_active"] is active]
    return result


@app.post("/api/offers", response_model=OfferOut, status_code=201)
def create_offer(payload: OfferIn, db: Session = Depends(get_db)):
    product = db.get(Product, payload.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Produkt nebyl nalezen.")
    if payload.valid_from and payload.valid_to and payload.valid_to < payload.valid_from:
        raise HTTPException(status_code=422, detail="Konec platnosti nesmí být před začátkem.")
    offer = Offer(**payload.model_dump())
    db.add(offer)
    db.commit()
    db.refresh(offer)
    return offer_to_dict(offer)


@app.put("/api/offers/{offer_id}", response_model=OfferOut)
def update_offer(offer_id: int, payload: OfferIn, db: Session = Depends(get_db)):
    offer = db.get(Offer, offer_id)
    if not offer:
        raise HTTPException(status_code=404, detail="Nabídka nebyla nalezena.")
    if not db.get(Product, payload.product_id):
        raise HTTPException(status_code=404, detail="Produkt nebyl nalezen.")
    if payload.valid_from and payload.valid_to and payload.valid_to < payload.valid_from:
        raise HTTPException(status_code=422, detail="Konec platnosti nesmí být před začátkem.")
    for key, value in payload.model_dump().items():
        setattr(offer, key, value)
    db.commit()
    db.refresh(offer)
    return offer_to_dict(offer)


@app.delete("/api/offers/{offer_id}", status_code=204)
def delete_offer(offer_id: int, db: Session = Depends(get_db)):
    offer = db.get(Offer, offer_id)
    if not offer:
        raise HTTPException(status_code=404, detail="Nabídka nebyla nalezena.")
    db.delete(offer)
    db.commit()
