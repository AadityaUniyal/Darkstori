"""Database connection management."""
import os
from urllib.parse import urlparse, urlunparse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy import select, text
from sqlalchemy import event
from sqlalchemy.orm import Session, with_loader_criteria
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles

@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    """Compile PostgreSQL JSONB column type to JSON for SQLite dialect."""
    return "JSON"

from backend.core.config import settings
from backend.core.logger import logger

# Convert PostgreSQL URL to async format and handle SSL
def convert_to_async_url(url: str) -> str:
    """Convert database URL to async format, stripping sslmode param."""
    if not url:
        return "postgresql+asyncpg://"
    if url.startswith("sqlite"):
        if url.startswith("sqlite+aiosqlite://"):
            return url
        return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    parsed = urlparse(url)
    # Strip DSN params that asyncpg doesn't accept directly.
    if parsed.query:
        params = [
            p for p in parsed.query.split("&")
            if not p.startswith("sslmode=") and not p.startswith("channel_binding=")
        ]
        new_query = "&".join(params)
    else:
        new_query = ""
    return urlunparse((
        "postgresql+asyncpg",
        parsed.netloc,
        parsed.path,
        parsed.params,
        new_query,
        parsed.fragment,
    ))

def is_placeholder_db_url(url: str) -> bool:
    if not url:
        return True
    return any(p in url for p in ["host:port", "username:password", "your_host", "example.com"])

if settings.ENVIRONMENT == "testing":
    DATABASE_URL = "sqlite+aiosqlite:///:memory:"
elif is_placeholder_db_url(settings.DATABASE_URL) and settings.ENVIRONMENT != "production":
    logger.warning("Placeholder DATABASE_URL detected; falling back to local SQLite: sqlite+aiosqlite:///darkstori.db")
    DATABASE_URL = "sqlite+aiosqlite:///darkstori.db"
else:
    DATABASE_URL = convert_to_async_url(settings.DATABASE_URL)

# SSL required for Neon PostgreSQL
connect_args = {"ssl": True} if "neon.tech" in (settings.DATABASE_URL or "") else {}

# Configure connection pool arguments dynamically based on the database dialect
is_sqlite = DATABASE_URL.startswith("sqlite")
is_serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

if is_sqlite and ":memory:" in DATABASE_URL:
    # One shared connection is the only way to keep an in-memory database
    # alive across sessions; it is safe only for tests.
    engine = create_async_engine(
        DATABASE_URL,
        echo=settings.DEBUG,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
elif is_sqlite:
    # File-backed SQLite (local development, demos): one connection per
    # session. StaticPool here made concurrent requests share one connection,
    # so one request's COMMIT failed on another's open statement (found by
    # loadtest/run_load.py: 78-88 % errors at 16-64 concurrent writers).
    engine = create_async_engine(
        DATABASE_URL,
        echo=settings.DEBUG,
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")  # readers do not block the writer
        cursor.execute("PRAGMA busy_timeout=30000")  # writers queue instead of failing
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
elif is_serverless:
    engine = create_async_engine(
        DATABASE_URL,
        echo=settings.DEBUG,
        poolclass=NullPool,
        connect_args=connect_args,
    )
else:
    engine = create_async_engine(
        DATABASE_URL,
        echo=settings.DEBUG,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_pre_ping=True,
        connect_args=connect_args,
    )

class TenantScopedSession(AsyncSession):
    """Intercepts select, update, and delete queries to automatically apply tenant filters."""
    
    async def execute(self, statement, params=None, execution_options=None, bind_arguments=None, **kwargs):
        from backend.core.tenant import get_current_tenant_id
        from backend.database.models.models import Base, DarkStore, User

        tenant_id = get_current_tenant_id()

        if tenant_id is not None and getattr(statement, "is_select", False):
            # Apply tenant criteria to ORM entities even inside joins and nested
            # selects; the previous FROM-clause rewrite missed those shapes.
            dark_store_filter = (
                DarkStore.organization_id == tenant_id
                if tenant_id > 0
                else DarkStore.organization_id.is_(None)
            )
            user_filter = (
                User.organization_id == tenant_id
                if tenant_id > 0
                else User.organization_id.is_(None)
            )
            tenant_options = [
                with_loader_criteria(DarkStore, dark_store_filter, include_aliases=True),
                with_loader_criteria(User, user_filter, include_aliases=True),
            ]
            # Apply the same tenant boundary to every mapped record that owns an
            # organization_id, including audit, inventory ledger, and workflows.
            for mapper in Base.registry.mappers:
                model = mapper.class_
                if model in (DarkStore, User) or "organization_id" not in mapper.columns:
                    continue
                tenant_filter = (
                    model.organization_id == tenant_id
                    if tenant_id > 0
                    else model.organization_id.is_(None)
                )
                tenant_options.append(with_loader_criteria(model, tenant_filter, include_aliases=True))
            statement = statement.options(*tenant_options)
        elif tenant_id is not None and (getattr(statement, "is_update", False) or getattr(statement, "is_delete", False)):
            table = getattr(statement, "table", None)
            tenant_column = table.c.get("organization_id") if table is not None else None
            if tenant_column is not None:
                statement = statement.where(
                    tenant_column == tenant_id if tenant_id > 0 else tenant_column.is_(None)
                )

        if params is not None:
            kwargs["params"] = params
        if execution_options is not None:
            kwargs["execution_options"] = execution_options
        if bind_arguments is not None:
            kwargs["bind_arguments"] = bind_arguments
        return await super().execute(statement, **kwargs)


class TenantSyncSession(Session):
    """Sync session behind every TenantScopedSession.

    Write-side tenant rules live in a ``before_flush`` listener on this class
    rather than in an ``AsyncSession.flush`` override: ``await db.commit()`` and
    autoflush both flush through the sync session and never call the async
    override, so rules placed there silently did not run for most routes.
    """


@event.listens_for(TenantSyncSession, "before_flush")
def _enforce_tenant_ownership(session, flush_context, instances):
    """Stamp tenant ownership and keep store-owned rows consistent with their store.

    * Inside a request, new rows are stamped with the caller's organization and
      a row claiming another organization is rejected.
    * Any row with a ``store_id`` must belong to its store's organization. With
      no tenant (seeds, scripts, background jobs) the organization is derived
      from the store, so such rows never end up ownerless and invisible.
    """
    from backend.core.tenant import get_current_tenant_id
    from backend.database.models.models import Base, DarkStore

    tenant_id = get_current_tenant_id()
    expected_org = tenant_id or None  # tenant 0 (demo workspace) owns NULL rows
    mappers = {mapper.class_: mapper for mapper in Base.registry.mappers}
    store_orgs = {}

    for instance in list(session.new) + list(session.dirty):
        mapper = mappers.get(type(instance))
        if mapper is None or "organization_id" not in mapper.columns:
            continue

        if tenant_id is not None:
            existing_org = getattr(instance, "organization_id", None)
            if existing_org is not None and existing_org != expected_org:
                raise PermissionError("Cannot create a record for a different organization")
            if instance in session.new:
                instance.organization_id = expected_org

        store_id = getattr(instance, "store_id", None) if "store_id" in mapper.columns else None
        if isinstance(instance, DarkStore) or store_id is None:
            continue
        if store_id not in store_orgs:
            # Plain sync execute bypasses the async tenant filter on purpose:
            # ownership is checked against the store's true owner.
            with session.no_autoflush:
                store_orgs[store_id] = session.execute(
                    select(DarkStore.organization_id).where(DarkStore.id == store_id)
                ).scalar_one_or_none()
        store_org = store_orgs[store_id]
        if tenant_id is None and instance.organization_id is None:
            instance.organization_id = store_org
        elif instance.organization_id != store_org:
            raise PermissionError("Record organization does not match its store's organization")


# Session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=TenantScopedSession,
    sync_session_class=TenantSyncSession,
    expire_on_commit=False,
)

async def init_db():
    """Use isolated metadata setup in tests and serverless; require Alembic for every shared database."""
    from backend.database.models.models import Base
    try:
        if (engine.dialect.name == "sqlite" and settings.ENVIRONMENT in ("testing", "development")) or is_serverless:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database metadata initialized for development/serverless")
            return

        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from pathlib import Path

        project_root = Path(__file__).resolve().parents[2]
        migration_config = Config(str(project_root / "alembic.ini"))
        expected_heads = set(ScriptDirectory.from_config(migration_config).get_heads())
        try:
            async with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    has_alembic = await conn.scalar(
                        text("SELECT 1 FROM information_schema.tables WHERE table_name = 'alembic_version'")
                    )
                    if not has_alembic:
                        # Never stamp an unmigrated database as "at head": that
                        # marks every migration as applied without running it,
                        # so missing tables/columns only surface as runtime errors.
                        raise RuntimeError("alembic_version table not found")

                rows = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
        except Exception as exc:
            raise RuntimeError(
                "Database migration state is missing. Initialize an isolated database and run "
                "python -m alembic -c alembic.ini upgrade head before starting the app."
            ) from exc
        current_revisions = set(rows)
        if current_revisions != expected_heads:
            raise RuntimeError(
                "Database migrations are not at Alembic head. "
                f"Expected {sorted(expected_heads)}, found {sorted(current_revisions)}. "
                "Run python -m alembic -c alembic.ini upgrade head after reviewing the migration plan."
            )
        logger.info("Database connectivity and Alembic revision verified")
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
        raise


async def close_db():
    """Close database connection."""
    if not (engine.dialect.name == "sqlite" and ":memory:" in str(engine.url)):
        await engine.dispose()
    logger.info("Database connection closed")

async def get_db():
    """Dependency to get a database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()

# Alias for compatibility
def get_async_session():
    """Get async database session (context manager)."""
    return AsyncSessionLocal()
