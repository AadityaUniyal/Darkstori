"""Zero-Waste Perishables Resilience Engine API Routes.

Handles inventory fresh-produce decay simulation, markdown scheduling,
quality verification via photo analysis, and QR scan workflows.
"""

from datetime import date, datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.logger import logger
from backend.core.security import require_roles, verify_token, verify_token_optional
from backend.database.connection import get_db
from backend.database.models.models import AuditLog, DarkStore, ProductBatch
from backend.services.markdown_rule import calculate_sigmoid_discount  # noqa: F401 (re-exported)

router = APIRouter()


# The rule lives in backend/services/markdown_rule.py so the offline policy
# simulator evaluates exactly the function production uses.


# ── Schemas ─────────────────────────────────────────────────────────────────

class BatchCreate(BaseModel):
    product_name: str
    category: str
    store_id: int
    quantity: int = Field(default=10, ge=1)
    base_price: float = Field(gt=0)
    shelf_life_hours: float = Field(default=48.0, gt=0)
    decay_rate_per_hour: float = Field(default=0.02, ge=0)


class BatchResponse(BaseModel):
    id: int
    product_name: str
    category: str
    store_id: Optional[int] = None
    quantity: int
    base_price: float
    current_price: float
    discount_rate: float
    freshness_score: float
    arrival_time: datetime
    expiry_time: datetime
    decay_rate_per_hour: float
    qr_code_hash: Optional[str] = None
    last_verified_photo: Optional[str] = None
    bruising_percent: float
    color_state: str

    model_config = {"from_attributes": True}


class DecayRequest(BaseModel):
    hours: float
    city: Optional[str] = None
    temp_failure: bool = False


class ScanRequest(BaseModel):
    qr_code_hash: str
    store_id: Optional[int] = None


class VerifyPhotoRequest(BaseModel):
    batch_id: int
    photo_url: str
    bruising_percent: float = Field(ge=0, le=100)
    color_state: str
    freshness_score: float = Field(ge=0, le=1)


class OcrRequest(BaseModel):
    image_url: str


def _scope_batch_query(query, payload: Optional[dict]):
    payload = payload or {}
    organization_id = payload.get("org_id") or payload.get("organization_id")
    if str(organization_id or "").isdigit() and int(organization_id) > 0:
        return query.join(DarkStore, ProductBatch.store_id == DarkStore.id).where(
            DarkStore.organization_id == int(organization_id)
        )
    return query.outerjoin(DarkStore, ProductBatch.store_id == DarkStore.id)


# ── Endpoints ───────────────────────────────────────────────────────────────

@router.get("/batches", response_model=List[BatchResponse])
async def get_batches(
    city: Optional[str] = None,
    category: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    payload: Optional[dict] = Depends(verify_token_optional),
):
    """Retrieve active perishable produce batches."""
    query = _scope_batch_query(select(ProductBatch), payload)

    # Filter by city (requires joining DarkStore)
    if city:
        query = query.where(func.lower(DarkStore.city) == func.lower(city))

    if category:
        query = query.where(func.lower(ProductBatch.category) == func.lower(category))

    result = await db.execute(query)
    batches = result.scalars().all()
    return list(batches)


@router.post("/batches", response_model=BatchResponse)
async def create_batch(
    req: BatchCreate,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin", "director", "executive", "store-gm", "store_gm", "gm")),
):
    """Add a new inventory batch to track for perishable dynamic markdown."""
    import time
    now = datetime.now()
    expiry = now + timedelta(hours=req.shelf_life_hours)
    qr_hash = f"qr_{req.product_name[:3].lower()}_{int(time.time())}"

    store_query = select(DarkStore).where(DarkStore.id == req.store_id)
    organization_id = payload.get("org_id") or payload.get("organization_id")
    if str(organization_id or "").isdigit() and int(organization_id) > 0:
        store_query = store_query.where(DarkStore.organization_id == int(organization_id))
    else:
        store_query = store_query.where(DarkStore.organization_id.is_(None))
    store = (await db.execute(store_query)).scalar_one_or_none()
    if not store:
        raise HTTPException(status_code=404, detail="Store not found")
    
    new_batch = ProductBatch(
        product_name=req.product_name,
        category=req.category,
        store_id=req.store_id,
        quantity=req.quantity,
        base_price=req.base_price,
        current_price=req.base_price,
        discount_rate=0.0,
        freshness_score=1.0,
        arrival_time=now,
        expiry_time=expiry,
        decay_rate_per_hour=req.decay_rate_per_hour,
        qr_code_hash=qr_hash,
        bruising_percent=0.0,
        color_state="Fresh/Optimal",
    )
    db.add(new_batch)
    await db.commit()
    await db.refresh(new_batch)
    return new_batch


@router.delete("/batches/{batch_id}")
async def delete_batch(
    batch_id: int,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Delete a perishable batch (e.g. after full sale or clearance)."""
    result = await db.execute(_scope_batch_query(select(ProductBatch), payload).where(ProductBatch.id == batch_id))
    batch = result.scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail="Product batch not found")
    await db.delete(batch)
    await db.commit()
    return {"message": "Batch removed successfully"}


@router.post("/batches/decay", response_model=List[BatchResponse])
async def simulate_decay(
    req: DecayRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Simulate decay over time, updating freshness and markdown pricing dynamically."""
    query = _scope_batch_query(select(ProductBatch), payload)
    if req.city:
        query = query.where(DarkStore.city == req.city)

    result = await db.execute(query)
    batches = result.scalars().all()

    decay_multiplier = 2.5 if req.temp_failure else 1.0

    updated_batches = []
    for b in batches:
        hours_to_decay = req.hours
        total_decay = b.decay_rate_per_hour * hours_to_decay * decay_multiplier
        b.freshness_score = max(0.0, b.freshness_score - total_decay)

        # Dynamic pricing rule based on continuous Sigmoid freshness decay
        b.discount_rate = calculate_sigmoid_discount(b.freshness_score)
        b.current_price = round(b.base_price * (1.0 - b.discount_rate), 2)
        if req.temp_failure:
            b.color_state = "Accelerated Decay / Temperature Breach"
        updated_batches.append(b)

    if updated_batches:
        await db.commit()
        for b in updated_batches:
            await db.refresh(b)
        return updated_batches

    return []


@router.post("/batches/scan-qr", response_model=BatchResponse)
async def scan_qr_crate(
    req: ScanRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Scan QR code on a crate to get current batch status."""
    query = _scope_batch_query(select(ProductBatch), payload).where(ProductBatch.qr_code_hash == req.qr_code_hash)
    if req.store_id:
        query = query.where(ProductBatch.store_id == req.store_id)

    result = await db.execute(query)
    batch = result.scalar_one_or_none()

    if not batch:
        raise HTTPException(status_code=404, detail="Batch with this QR code not found")

    return batch


@router.post("/batches/verify-photo", response_model=BatchResponse)
async def verify_photo(
    req: VerifyPhotoRequest,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Persist quality measurements supplied by a configured external vision client."""
    query = _scope_batch_query(select(ProductBatch), payload).where(ProductBatch.id == req.batch_id)
    result = await db.execute(query)
    batch = result.scalar_one_or_none()

    if not batch:
        raise HTTPException(status_code=404, detail="Product batch not found")

    batch.last_verified_photo = req.photo_url
    batch.bruising_percent = req.bruising_percent
    batch.color_state = req.color_state
    batch.freshness_score = req.freshness_score

    # Continuous Dynamic Sigmoid markdown pricing update
    batch.discount_rate = calculate_sigmoid_discount(batch.freshness_score)
    batch.current_price = round(batch.base_price * (1.0 - batch.discount_rate), 2)

    await db.commit()
    await db.refresh(batch)

    logger.info(f"Produce quality verified: Batch #{batch.id} - Freshness {batch.freshness_score * 100:.1f}%")
    return batch


@router.post("/batches/ocr-expiry")
async def ocr_expiry(
    req: OcrRequest,
    payload: dict = Depends(verify_token),
):
    """OCR is unavailable until an OCR provider is configured."""
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Expiry OCR is not configured. Enter the package expiry date manually.",
    )


# ── Bayesian Multi-Armed Bandit Dynamic Markdown ─────────────────────────────

class DynamicMarkdownApplyIn(BaseModel):
    # A price change must target one exact batch. Fuzzy SKU-name matching
    # (and an empty body, which matched the first batch in the table) could
    # silently reprice the wrong inventory.
    batch_id: int = Field(gt=0)
    sku_name: Optional[str] = None  # display only; never used for lookup
    store_id: Optional[int] = None
    discount_pct: float = Field(ge=0.0, le=0.90)
    arm_name: str = "operator-selected discount"  # label only; no bandit runs server-side
    projected_salvage_units: int = Field(default=0, ge=0)
    net_economic_gain_inr: float = 0.0


@router.post("/dynamic-markdown/apply")
async def apply_dynamic_markdown(
    req: DynamicMarkdownApplyIn,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(require_roles("admin", "store-gm", "store_gm", "gm")),
):
    """
    Apply an operator-chosen markdown to one batch and audit it.

    The discount is supplied by the caller (the UI's policy explorer); this
    endpoint does not itself run a bandit. Tenant isolation comes from the
    session-level filter on ProductBatch.organization_id, so a batch owned by
    another organization is indistinguishable from a missing one (404).
    """
    query = select(ProductBatch).where(ProductBatch.id == req.batch_id)
    if req.store_id:
        query = query.where(ProductBatch.store_id == req.store_id)

    batch = (await db.execute(query)).scalars().first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inventory batch not found")

    batch_id = batch.id
    product_name = batch.product_name
    old_price = batch.current_price or batch.base_price
    batch.discount_rate = req.discount_pct
    batch.current_price = round(batch.base_price * (1.0 - req.discount_pct), 2)
    new_price = batch.current_price

    raw_user_id = payload.get("user_id")
    audit = AuditLog(
        user_id=int(raw_user_id) if str(raw_user_id or "").isdigit() else None,
        action="DYNAMIC_MARKDOWN_APPLIED",
        target_table="product_batches",
        target_id=batch_id,
        previous_state={"current_price": old_price},
        new_state={
            "batch_id": batch_id,
            "sku_name": product_name,
            "discount_pct": req.discount_pct,
            "arm_name": req.arm_name,
            "old_price": old_price,
            "new_price": new_price,
            "projected_salvage_units": req.projected_salvage_units,
            "net_economic_gain_inr": req.net_economic_gain_inr,
            "applied_at": datetime.now().isoformat()
        }
    )
    db.add(audit)
    await db.commit()

    return {
        "status": "applied",
        "batch_id": batch_id,
        "product_name": product_name,
        "discount_pct": req.discount_pct,
        "old_price": old_price,
        "new_price": new_price,
        "arm_name": req.arm_name,
        "salvage_units": req.projected_salvage_units,
        "catalog_sync": "not_performed",
        "message": f"Markdown {round(req.discount_pct * 100)}% recorded for {product_name}. No external catalog was updated."
    }
