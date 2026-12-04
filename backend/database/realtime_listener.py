import asyncio
import json
import asyncpg
from backend.core.config import settings
from backend.core.logger import logger


def notification_tenant(event_data):
    """Owning organization of a ``notify_table_change`` payload.

    The trigger (alembic 004) sends ``{"table", "action", "data": row}``, so the
    owner is ``data.organization_id``; a NULL owner means the demo workspace.
    """
    if not isinstance(event_data, dict):
        return None
    row = event_data.get("data")
    if isinstance(row, dict) and row.get("organization_id") is not None:
        return row["organization_id"]
    return event_data.get("organization_id")


async def start_realtime_listener(sio):
    """Listens for pg_notify events on 'darkstor_events' channel and forwards to Socket.IO."""
    logger.info("Starting real-time PostgreSQL database listener...")
    
    # Extract database URL
    db_url = settings.DATABASE_URL
    if db_url.startswith("postgresql+asyncpg://"):
        db_url = db_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    
    # Check if Neon PostgreSQL SSL is required
    ssl = "require" if "neon.tech" in db_url else False

    while True:
        conn = None
        try:
            logger.info("Connecting to PostgreSQL for notifications...")
            conn = await asyncpg.connect(db_url, ssl=ssl)
            
            async def handle_notification(connection, pid, channel, payload):
                try:
                    event_data = json.loads(payload)
                    logger.debug(f"Received real-time event: {event_data}")
                    # Route to the owning organization's room; events without
                    # an owner belong to the unassigned demo workspace.
                    from backend.core.realtime import emit_to_tenant
                    await emit_to_tenant(sio, "db_event", event_data, notification_tenant(event_data))
                except Exception as e:
                    logger.error(f"Error handling notification payload: {e}")

            await conn.add_listener("darkstor_events", handle_notification)
            logger.info("Real-time PostgreSQL listener connected and listening to 'darkstor_events'")
            
            # Keep connection alive with periodic healthcheck pings
            while True:
                await asyncio.sleep(30)
                await conn.execute("SELECT 1;")
                
        except asyncio.CancelledError:
            logger.info("Real-time listener task cancelled")
            if conn:
                try:
                    await conn.close()
                except Exception:
                    pass
            break
        except Exception as e:
            logger.error(f"PostgreSQL listener error: {e}. Retrying in 5 seconds...")
            if conn:
                try:
                    await conn.close()
                except Exception:
                    pass
            await asyncio.sleep(5)
