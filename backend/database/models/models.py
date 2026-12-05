"""SQLAlchemy models for Darkstori.

Tenancy and auth (Organization, User, ApiKey, RefreshToken), stores and their
stock (DarkStore, ProductBatch, StockLedger, IngestReceipt), the markdown
decision loop (MarkdownDecision, OutboxEvent), order events and the audit log.
Tables from earlier versions of the product live in ``legacy.py``.
"""

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, Date, DateTime, text
from sqlalchemy import (
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.types import TypeDecorator

@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    """Compile PostgreSQL JSONB column type to JSON for SQLite dialect."""
    return "JSON"

from sqlalchemy.orm import declarative_base, relationship, synonym
from sqlalchemy.sql import func
from backend.core.encryption import EncryptedString

Base = declarative_base()


class UTCDateTime(TypeDecorator):
    """A ``TIMESTAMP WITHOUT TIME ZONE`` column that always holds naive UTC.

    Callers may pass timezone-aware datetimes (webhook payloads carry ``Z`` or an
    offset); they are converted to UTC and stripped here. asyncpg rejects aware
    values for a naive column, and SQLite would silently store mixed forms, so
    the conversion lives in the column type rather than at each call site.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), unique=True, nullable=False)
    subscription_tier = Column(String(50), default="Growth")
    # Signing secret for inbound webhooks (backend/services/inbound_webhook.py),
    # encrypted at rest; NULL until an admin creates one.
    inbound_webhook_secret = Column(EncryptedString(255), nullable=True)
    inbound_webhook_secret_rotated_at = Column(UTCDateTime, nullable=True)
    created_at = Column(UTCDateTime, server_default=func.now())
    updated_at = Column(UTCDateTime, server_default=func.now(), onupdate=func.now())

    users = relationship("User", back_populates="organization")
    dark_stores = relationship("DarkStore", back_populates="organization")


class DarkStore(Base):
    __tablename__ = "dark_stores"

    id = Column(Integer, primary_key=True, autoincrement=True)
    platform = Column(String(50), nullable=False, default="Darkstori")
    store_name = Column(String(200))
    name = synonym("store_name")
    store_code = Column(String(50))

    def __init__(self, **kwargs):
        if "name" in kwargs and "store_name" not in kwargs:
            kwargs["store_name"] = kwargs.pop("name")
        if "lat" in kwargs and "latitude" not in kwargs:
            kwargs["latitude"] = kwargs.pop("lat")
        if "lng" in kwargs and "longitude" not in kwargs:
            kwargs["longitude"] = kwargs.pop("lng")
        if "platform" not in kwargs:
            kwargs["platform"] = "Darkstori"
        super().__init__(**kwargs)
    city = Column(String(100), nullable=False)
    pincode = Column(String(10))
    address = Column(Text)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    city_tier = Column(String(20))
    is_active = Column(Boolean, default=True)
    opening_time = Column(Time)
    closing_time = Column(Time)
    is_24x7 = Column(Boolean, default=False)
    delivery_radius_km = Column(Float)
    storage_capacity_sqft = Column(Integer)
    daily_order_capacity = Column(Integer)
    staff_count = Column(Integer)
    avg_delivery_time_mins = Column(Float)
    avg_rating = Column(Float)
    total_orders_served = Column(Integer)
    date_opened = Column(Date)
    date_added = Column(Date)
    source = Column(String(50))
    neighborhood_id = Column(Integer)  # legacy column; its table was dropped in 011
    estimated_daily_orders = Column(Integer)
    store_type = Column(String(50))
    # Which markdown policy the decision loop applies here: "sigmoid" (freshness
    # rule) or "dp" (inventory-aware plan). See backend/services/markdown_policy.py.
    markdown_policy = Column(String(20), nullable=False, default="sigmoid", server_default="sigmoid")
    # Share of recommendations whose discount is drawn at random from the guarded
    # action set (backend/services/exploration.py); 0 turns exploration off.
    exploration_rate = Column(Float, nullable=False, default=0.0, server_default="0")
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    created_at = Column(UTCDateTime, server_default=func.now())
    updated_at = Column(UTCDateTime, server_default=func.now(), onupdate=func.now())

    organization = relationship("Organization", back_populates="dark_stores")
    order_events = relationship("OrderEvent", back_populates="store")

    __table_args__ = (
        Index("idx_store_location", "latitude", "longitude"),
        Index("idx_store_active_platform", "is_active", "platform"),
        Index("idx_dark_stores_neighborhood", "neighborhood_id"),
        Index("idx_dark_stores_city_pincode", "city", "pincode"),
    )


class OrderEvent(Base):
    """An operator-owned order event received from an OMS or dispatch system.

    Synthetic benchmark rows deliberately remain in ``orders_synthetic`` and
    are never returned by live analytics endpoints.
    """
    __tablename__ = "order_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, index=True)
    store_id = Column(Integer, ForeignKey("dark_stores.id"), nullable=False, index=True)
    source = Column(String(80), nullable=False)
    source_event_id = Column(String(160), nullable=False)
    event_type = Column(String(50), nullable=False)
    occurred_at = Column(UTCDateTime, nullable=False, index=True)
    order_value = Column(Float)
    delivery_mins = Column(Float)
    delivery_latitude = Column(Float)
    delivery_longitude = Column(Float)
    pincode = Column(String(10))
    payload = Column(JSON, nullable=False, default=dict)
    received_at = Column(UTCDateTime, server_default=func.now(), nullable=False)

    store = relationship("DarkStore", back_populates="order_events")

    __table_args__ = (
        UniqueConstraint("organization_id", "source", "source_event_id", name="uq_order_event_source"),
        Index("idx_order_events_org_occurred", "organization_id", "occurred_at"),
    )


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(255), unique=True, nullable=False)
    username = Column(String(100), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(EncryptedString(200))
    role = Column(String(50), default="user")
    is_active = Column(Boolean, default=True)
    is_verified = Column(Boolean, default=False)
    created_at = Column(UTCDateTime, server_default=func.now())
    updated_at = Column(UTCDateTime, server_default=func.now(), onupdate=func.now())
    last_login = Column(UTCDateTime)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)

    organization = relationship("Organization", back_populates="users")

    __table_args__ = (Index("idx_users_last_login", "last_login"),)


class ApiKey(Base):
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    key_prefix = Column(String(8), nullable=False)
    key_hash = Column(String(128), nullable=False)
    name = Column(String(100), server_default="default")
    is_active = Column(Boolean, server_default=text("true"))
    last_used_at = Column(UTCDateTime)
    expires_at = Column(UTCDateTime)
    created_at = Column(UTCDateTime, server_default=func.now())

    __table_args__ = (Index("idx_apikey_user", "user_id", "is_active"),)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    token_jti = Column(String(64), unique=True, nullable=False)
    expires_at = Column(UTCDateTime, nullable=False)
    revoked = Column(Boolean, server_default=text("false"))
    created_at = Column(UTCDateTime, server_default=func.now())

    __table_args__ = (
        Index("idx_refresh_user_revoked", "user_id", "revoked"),
        Index("idx_refresh_expires", "expires_at"),
        Index("idx_refresh_jti", "token_jti"),
    )


class ProductBatch(Base):
    __tablename__ = "product_batches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # Denormalized from dark_stores so the session-level tenant filter isolates
    # batches even in queries that never join through the store.
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    product_name = Column(String(200), nullable=False)
    category = Column(String(100), nullable=False)  # e.g. Fruits, Vegetables, Dairy
    store_id = Column(Integer, ForeignKey("dark_stores.id"))
    quantity = Column(Integer, default=10)  # in kg or units
    base_price = Column(Float, nullable=False)
    current_price = Column(Float, nullable=False)
    discount_rate = Column(Float, default=0.0)
    freshness_score = Column(Float, default=1.0)  # 1.0 = super fresh, 0.0 = decayed
    arrival_time = Column(UTCDateTime, default=func.now())
    expiry_time = Column(UTCDateTime, nullable=False)
    decay_rate_per_hour = Column(Float, default=0.02)
    qr_code_hash = Column(String(100), unique=True, nullable=True)
    last_verified_photo = Column(String(300), nullable=True)
    bruising_percent = Column(Float, default=0.0)
    color_state = Column(String(50), default="Greenish/Fresh")
    # Optimistic lock: every ORM UPDATE checks and bumps this, so two operators
    # editing the same batch cannot silently overwrite each other (the loser
    # gets StaleDataError, surfaced as HTTP 409).
    version_id = Column(Integer, nullable=False, default=1, server_default="1")
    # Source time of the newest snapshot applied to this batch. A snapshot that
    # is older (delivered late or replayed out of order) is ignored instead of
    # winding the stock level back.
    source_updated_at = Column(UTCDateTime, nullable=True)

    __mapper_args__ = {"version_id_col": version_id}


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String(100), nullable=False)
    target_table = Column(String(100))
    target_id = Column(Integer)
    previous_state = Column(JSON, nullable=True)
    new_state = Column(JSON, nullable=True)
    ip_address = Column(String(45))
    created_at = Column(UTCDateTime, server_default=func.now())

    user = relationship("User")


class StockLedger(Base):
    """Append-only stock movements. Rows are never updated or deleted by the app.

    ``product_batches.quantity`` is a projection of this table, written in the
    same transaction as each movement, so on-hand stock for a batch can always
    be recomputed as ``SUM(quantity_changed)`` and checked against it.
    """

    __tablename__ = "stock_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    store_id = Column(Integer, ForeignKey("dark_stores.id"), nullable=False)
    batch_id = Column(Integer, ForeignKey("product_batches.id", ondelete="SET NULL"), nullable=True)
    sku_name = Column(String(200), nullable=False)
    quantity_changed = Column(Integer, nullable=False)
    # RECEIVED, SOLD, WRITTEN_OFF or ADJUSTED. Only SOLD counts as demand.
    event_type = Column(String(20), nullable=True)
    reason = Column(String(50))  # how the movement was learned, e.g. WMS_SYNC_ADJUSTMENT
    unit_price = Column(Float, nullable=True)  # shelf price when the movement happened
    source = Column(String(80), nullable=True)
    occurred_at = Column(UTCDateTime, nullable=True)  # source time (naive UTC)
    receipt_id = Column(Integer, ForeignKey("ingest_receipts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(UTCDateTime, server_default=func.now())  # when we recorded it

    store = relationship("DarkStore")

    __table_args__ = (
        Index("idx_stock_ledger_store_sku", "store_id", "sku_name"),
        Index("idx_stock_ledger_created", "created_at"),
        Index("idx_stock_ledger_batch", "batch_id"),
    )


class IngestReceipt(Base):
    """One processed ingest request or source event, keyed for safe retries.

    A retry with the same key and the same payload returns the stored response
    and changes nothing; the same key with a different payload is rejected.
    """

    __tablename__ = "ingest_receipts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    source = Column(String(80), nullable=False)
    idempotency_key = Column(String(200), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    response = Column(JSON, nullable=False)
    created_at = Column(UTCDateTime, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("organization_id", "source", "idempotency_key", name="uq_ingest_receipts_key"),
    )


class OutboxEvent(Base):
    """Transactional outbox for side effects that leave the database.

    Rows are inserted in the same transaction as the state change they
    describe, then delivered at least once by ``backend.services.outbox``.
    Receivers de-duplicate on ``event_id``.
    """
    __tablename__ = "outbox_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    event_id = Column(String(64), nullable=False, unique=True)
    event_type = Column(String(64), nullable=False)
    aggregate_type = Column(String(50), nullable=False)
    aggregate_id = Column(Integer, nullable=False)
    payload = Column(JSON, nullable=False)
    # pending -> delivered | dead (after MAX_ATTEMPTS failures)
    status = Column(String(20), nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(UTCDateTime, nullable=False)  # naive UTC, set by the app
    last_error = Column(Text, nullable=True)
    last_http_status = Column(Integer, nullable=True)
    created_at = Column(UTCDateTime, server_default=func.now())
    delivered_at = Column(UTCDateTime, nullable=True)

    __table_args__ = (
        Index("ix_outbox_events_due", "status", "next_attempt_at"),
    )


class MarkdownDecision(Base):
    """An operator's decision on one markdown recommendation.

    State machine (see ``backend.services.decisions``)::

        (none)   --apply-->   applied --record outcome--> completed
        (none)   --defer-->   deferred --apply/dismiss--> applied | dismissed
        (none)   --dismiss--> dismissed

    One row per (batch, recommendation_key): the unique constraint is what makes
    two concurrent "apply" requests safe (the second gets HTTP 409).
    """
    __tablename__ = "markdown_decisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True, index=True)
    store_id = Column(Integer, ForeignKey("dark_stores.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("product_batches.id"), nullable=False, index=True)
    recommendation_key = Column(String(80), nullable=False)
    state = Column(String(20), nullable=False)
    reason = Column(Text, nullable=True)
    decided_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)

    price_before = Column(Float, nullable=True)
    price_after = Column(Float, nullable=True)
    discount_rate = Column(Float, nullable=True)
    applied_quantity = Column(Integer, nullable=True)
    physical_variance = Column(Integer, nullable=True)
    # Policy that produced the applied discount, and its inputs and expected
    # outcomes at the time (so outcomes can later be compared per policy).
    policy = Column(String(20), nullable=True)
    policy_snapshot = Column(JSON, nullable=True)
    # Probability that the logging policy recommended the applied discount
    # (1.0 without exploration); needed for off-policy evaluation.
    propensity = Column(Float, nullable=True)

    sold_units = Column(Integer, nullable=True)
    wasted_units = Column(Integer, nullable=True)
    remaining_units = Column(Integer, nullable=True)
    realized_avg_price = Column(Float, nullable=True)
    sold_revenue_inr = Column(Float, nullable=True)

    outbox_event_id = Column(Integer, ForeignKey("outbox_events.id"), nullable=True)
    created_at = Column(UTCDateTime, server_default=func.now())
    updated_at = Column(UTCDateTime, nullable=True)  # naive UTC, set by the app
    applied_at = Column(UTCDateTime, nullable=True)
    completed_at = Column(UTCDateTime, nullable=True)
    version_id = Column(Integer, nullable=False, default=1, server_default="1")

    outbox_event = relationship("OutboxEvent")

    __mapper_args__ = {"version_id_col": version_id}
    __table_args__ = (
        UniqueConstraint("batch_id", "recommendation_key", name="uq_markdown_decision_recommendation"),
        Index("ix_markdown_decisions_org_state", "organization_id", "state"),
    )
