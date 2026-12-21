from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .database import Base, engine, get_db
from .models import Offer, Product

STORES = ["Kaufland", "BILLA", "PENNY", "Albert"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Martha's Deal Tracker", version="0.1.0", lifespan=lifespan)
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


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}


@app.get("/api/config")
def config():
    return {"stores": STORES, "country_scope": "CZ", "version": app.version}


@app.get("/api/stats")
def stats(db: Session = Depends(get_db)):
    total = db.scalar(select(func.count(Product.id))) or 0
    active = db.scalar(select(func.count(Product.id)).where(Product.active.is_(True))) or 0
    offers = db.scalar(select(func.count(Offer.id))) or 0
    return {"products": total, "active_products": active, "offers": offers}


@app.get("/api/products", response_model=list[ProductOut])
def list_products(q: str | None = None, active: bool | None = None, db: Session = Depends(get_db)):
    stmt = select(Product).order_by(Product.name.collate("NOCASE"))
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(or_(
            Product.name.ilike(term),
            Product.brand.ilike(term),
            Product.synonyms.ilike(term),
        ))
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
        duplicate = db.scalar(select(Product).where(
            Product.ean == payload.ean, Product.id != product_id
        ))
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
    db.delete(product)
    db.commit()
