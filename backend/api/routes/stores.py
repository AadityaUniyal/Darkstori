"""Dark stores API routes."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.logger import logger
from backend.core.security import require_roles, verify_token, verify_token_optional
from backend.database.connection import get_db
from backend.database.models.models import DarkStore

# Who may add stores to an organization workspace (registration creates
# "executive" or "store-gm" accounts).
STORE_ADMIN_ROLES = ("admin", "director", "executive", "regional_head", "store-gm", "store_gm", "gm")

router = APIRouter()


def _scope_store_query(query, payload: Optional[dict]):
    if not payload:
        return query
    organization_id = payload.get("org_id") or payload.get("organization_id")
    if str(organization_id or "").isdigit() and int(organization_id) > 0:
        return query.where(DarkStore.organization_id == int(organization_id))
    return query


class StoreResponse(BaseModel):
    """Store response model."""

    id: int
    platform: str
    store_name: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None
    latitude: float
    longitude: float
    city_tier: Optional[str] = None
    is_active: bool = True

    model_config = {"from_attributes": True}


class StoreCreate(BaseModel):
    """Store creation model."""

    platform: str
    store_name: str
    city: str
    pincode: Optional[str]
    latitude: float
    longitude: float
    city_tier: Optional[str] = None
    storage_capacity_sqft: Optional[int] = None
    daily_order_capacity: Optional[int] = None
    source: str = "manual"


@router.get("", response_model=List[StoreResponse])
@router.get("/", response_model=List[StoreResponse], include_in_schema=False)
async def get_stores(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, le=1000),
    platform: Optional[str] = None,
    city: Optional[str] = None,
    city_tier: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    payload: Optional[dict] = Depends(verify_token_optional),
):
    """Active dark stores in the caller's workspace, optionally filtered."""
    query = _scope_store_query(select(DarkStore), payload).where(DarkStore.is_active.is_(True))

    if platform:
        query = query.where(func.lower(DarkStore.platform) == func.lower(platform))
    if city:
        query = query.where(func.lower(DarkStore.city) == func.lower(city))
    if city_tier:
        query = query.where(func.lower(DarkStore.city_tier) == func.lower(city_tier))

    query = query.offset(skip).limit(limit)

    result = await db.execute(query)
    return list(result.scalars().all())


@router.get("/stats")
async def get_store_stats(db: AsyncSession = Depends(get_db), payload: dict = Depends(verify_token)):
    """Get store statistics."""
    # Total stores
    total_query = _scope_store_query(select(func.count(DarkStore.id)), payload).where(DarkStore.is_active.is_(True))
    total_result = await db.execute(total_query)
    total_stores = total_result.scalar() or 0

    # By platform
    platform_query = (
        _scope_store_query(select(DarkStore.platform, func.count(DarkStore.id).label("count")), payload)
        .where(DarkStore.is_active.is_(True))
        .group_by(DarkStore.platform)
    )

    platform_result = await db.execute(platform_query)
    by_platform = {row[0]: row[1] for row in platform_result.all()}

    # By city tier
    tier_query = (
        _scope_store_query(select(DarkStore.city_tier, func.count(DarkStore.id).label("count")), payload)
        .where(DarkStore.is_active.is_(True))
        .group_by(DarkStore.city_tier)
    )

    tier_result = await db.execute(tier_query)
    by_tier = {row[0]: row[1] for row in tier_result.all()}

    return {
        "total_stores": total_stores,
        "by_platform": by_platform,
        "by_city_tier": by_tier,
    }


@router.get("/{store_id}", response_model=StoreResponse)
async def get_store(
    store_id: int,
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_token),
):
    """Get a single dark store by ID."""
    result = await db.execute(_scope_store_query(select(DarkStore), payload).where(DarkStore.id == store_id))
    store = result.scalar_one_or_none()

    if not store:
        raise HTTPException(status_code=404, detail="Store not found")

    return store


@router.post("", response_model=StoreResponse)
@router.post("/", response_model=StoreResponse, include_in_schema=False)
async def create_store(
    store: StoreCreate,
    payload: dict = Depends(require_roles(*STORE_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """Add a store to the caller's workspace.

    Only organization-scoped managers can; the shared sandbox (no organization)
    is read-mostly so one visitor cannot change what the next one sees.
    """
    organization_id = (payload or {}).get("org_id") or (payload or {}).get("organization_id")
    if not str(organization_id or "").isdigit() or int(organization_id) <= 0:
        raise HTTPException(status_code=403, detail="Create a workspace to add your own stores")
    db_store = DarkStore(**store.model_dump(), organization_id=int(organization_id))
    db.add(db_store)
    await db.commit()
    await db.refresh(db_store)

    logger.info(f"New store created: {store.store_name}")

    return db_store
