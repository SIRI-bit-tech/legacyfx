import logging
import os
from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import async_session
from app.services.mining_data import mining_data_service
from app.models.mining import MiningSubscription, MiningStatus, MiningPlan
from app.models.user import User
from app.models.finance import Transaction, TransactionType

logger = logging.getLogger(__name__)

import urllib.parse
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
settings = get_settings()
# APScheduler SQLAlchemyJobStore needs a synchronous driver (psycopg2) and real credentials
_url = make_url(settings.DATABASE_URL.strip().strip('"').strip("'"))
if _url.drivername.startswith("postgres"):
    _url = _url.set(drivername="postgresql+psycopg2")
if _url.database and "%" in _url.database:
    _url = _url.set(database=urllib.parse.unquote(_url.database))
if "neon.tech" in (_url.host or "") and "sslmode" not in _url.query:
    _url = _url.update_query_dict({"sslmode": "require"})

_sync_engine = create_engine(_url, pool_pre_ping=True)

# Initialize Scheduler with persistent job store for multi-worker deployments
jobstores = {
    'default': SQLAlchemyJobStore(engine=_sync_engine)
}
scheduler = AsyncIOScheduler(jobstores=jobstores)

async def update_mining_stats_job():
    """Job to update real-time mining stats every 10 minutes."""
    try:
        async with async_session() as db:
            logger.info("Updating real-time mining stats...")
            await mining_data_service.update_cached_stats(db)
    except Exception as e:
        logger.error(f"Error in update_mining_stats_job: {str(e)}")

async def process_mining_payouts_job():
    """Job to process mining earnings daily."""
    try:
        async with async_session() as db:
            logger.info("Processing daily mining payouts...")
            
            # Get today's date (UTC) to check if already paid
            today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            
            stmt = select(MiningSubscription, MiningPlan, User).join(
                MiningPlan, MiningSubscription.plan_id == MiningPlan.id
            ).join(User, MiningSubscription.user_id == User.id).where(
                MiningSubscription.status == MiningStatus.ACTIVE,
                # Only process subscriptions not yet paid today
                (MiningSubscription.last_paid_at.is_(None) | 
                 (MiningSubscription.last_paid_at < today))
            )
            
            result = await db.execute(stmt)
            rows = result.all()
            
            for sub, plan, user in rows:
                # Calculate daily earning
                earning = plan.daily_earnings
                
                # Update User Balance
                user.trading_balance += earning
                
                # Update Sub total earnings
                sub.total_earnings = (sub.total_earnings or 0.0) + earning
                
                # Update last paid timestamp
                sub.last_paid_at = datetime.utcnow()
                
                # Log Transaction
                import uuid
                tx = Transaction(
                    id=str(uuid.uuid4()),
                    user_id=user.id,
                    type=TransactionType.MINING_REWARD,
                    asset_symbol=plan.coin_symbol,
                    amount=earning,
                    description=f"Mining reward from {plan.name}",
                    status="COMPLETED",
                    created_at=datetime.utcnow()
                )
                db.add(tx)
            
            await db.commit()
            logger.info(f"Processed payouts for {len(rows)} active miners.")
            
    except Exception as e:
        logger.error(f"Error in process_mining_payouts_job: {str(e)}")
        await db.rollback()

def start_mining_background_tasks():
    """Add mining jobs to the scheduler and start it."""
    # Check if this process should run cron jobs (for multi-worker deployments)
    run_cron_worker = os.getenv('RUN_CRON_WORKER', 'false').lower() == 'true'
    
    if not run_cron_worker:
        logger.info("CRON worker disabled (RUN_CRON_WORKER=false). Skipping scheduler start.")
        return
    
    # Add Job: Update Stats Every 10 Minutes
    scheduler.add_job(
        update_mining_stats_job,
        trigger=IntervalTrigger(minutes=10),
        id='update_mining_stats',
        replace_existing=True,
        max_instances=1  # Prevent overlapping executions
    )
    
    # Add Job: Process Payouts Every 24 Hours
    scheduler.add_job(
        process_mining_payouts_job,
        trigger=IntervalTrigger(hours=24),
        id='process_mining_payouts',
        replace_existing=True,
        max_instances=1  # Prevent overlapping executions
    )
    
    if not scheduler.running:
        scheduler.start()
        logger.info("Mining background task scheduler started with persistent job store.")
