import logging
from sqlalchemy import text
from app.database import engine, Base

logger = logging.getLogger(__name__)


async def run_startup_migrations() -> None:
    """Create any missing tables on startup (fast single-query check first)."""
    try:
        async with engine.begin() as conn:
            dialect_name = conn.dialect.name
            if dialect_name == "postgresql":
                res = await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
                existing_tables = {row[0] for row in res.fetchall()}
                missing_tables = [
                    table for name, table in Base.metadata.tables.items()
                    if name not in existing_tables
                ]
                if missing_tables:
                    logger.info(f"Creating {len(missing_tables)} missing table(s)...")
                    await conn.run_sync(
                        lambda sync_conn: Base.metadata.create_all(sync_conn, tables=missing_tables)
                    )
            else:
                await conn.run_sync(Base.metadata.create_all)
        logger.info("Database migrations completed")
    except Exception as exc:
        logger.error(f"Database migration failed: {str(exc)}")
        raise RuntimeError("Database migration failed. Check logs for details.") from exc
