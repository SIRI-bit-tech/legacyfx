from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query, Body
import html
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, update
import sqlalchemy as sa
from typing import List, Optional
from datetime import datetime, timedelta
import uuid
import logging

from app.database import get_db, get_read_db
from app.models.user import User, UserStatus
from app.models.admin import Admin
from app.models.asset import Asset
from app.models.finance import (
    Deposit, Withdrawal, DepositStatus, WithdrawalStatus, 
    Transaction, TransactionType, UserSubscription, SubscriptionPlan
)
from app.models.deposit_addresses import DepositAddress
from app.models.mining import MiningPlan, MiningSubscription, MiningStatus
from app.models.settings import SystemSettings
from app.models.trading import ExecutionTrade, Position, PositionStatus, OrderSide
from app.utils.admin_auth import get_current_admin
from app.utils.market import get_live_price
from app.schemas.admin import AdminRegisterRequest, AdminLoginRequest, AdminAuthResponse
from app.services.admin_auth_service import register_admin_account, login_admin_account
from pydantic import BaseModel
from app.models.notification import Notification
from app.utils.email import send_email, create_email_template

# Tier ranking for preventing downgrades
TIER_RANKING = {
    "BASIC": 1,
    "PRO": 2, 
    "ELITE": 3,
    "PRIME_MASTER": 4
}

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

logger = logging.getLogger(__name__)

@router.post("/auth/register")
async def register_admin(request: AdminRegisterRequest, db: AsyncSession = Depends(get_db)):
    """Strongly verified admin registration using a secret environment code."""
    return await register_admin_account(
        db=db,
        name=request.name,
        email=request.email,
        password=request.password,
        admin_code=request.admin_code
    )


@router.post("/auth/login", response_model=AdminAuthResponse)
async def login_admin(request: AdminLoginRequest, db: AsyncSession = Depends(get_db)):
    """Admin login using a dedicated admin account."""
    return await login_admin_account(
        db=db,
        email=request.email,
        password=request.password
    )


@router.post("/auth/validate")
async def validate_admin_token(
    current_admin: Admin = Depends(get_current_admin)
):
    """Validate admin token and return admin session info."""
    return {
        "admin": {
            "id": current_admin.id,
            "email": current_admin.email,
            "name": current_admin.name,
            "status": current_admin.status.value
        },
        "valid": True
    }

# Helper dependency to check if user is admin
async def require_admin(current_admin: Admin = Depends(get_current_admin)) -> Admin:
    return current_admin

@router.get("/stats")
async def get_platform_stats(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """Get overall platform statistics for admin dashboard."""
    # Total Users
    user_stmt = select(func.count(User.id))
    user_count = (await db.execute(user_stmt)).scalar() or 0
    
    # Total Deposits
    dep_stmt = select(func.sum(Deposit.fiat_amount)).where(Deposit.status == DepositStatus.CONFIRMED)
    total_deposits = (await db.execute(dep_stmt)).scalar() or 0.0
    
    # Pending Actions
    pending_dep = select(func.count(Deposit.id)).where(Deposit.status == DepositStatus.PENDING)
    pending_with = select(func.count(Withdrawal.id)).where(Withdrawal.status == WithdrawalStatus.PENDING_APPROVAL)
    
    # Pending KYC
    from app.models.user import KYCStatus
    pending_kyc = select(func.count(User.id)).where(User.kyc_status == KYCStatus.PENDING)
    
    p_dep = (await db.execute(pending_dep)).scalar() or 0
    p_with = (await db.execute(pending_with)).scalar() or 0
    p_kyc = (await db.execute(pending_kyc)).scalar() or 0
    
    return {
        "total_users": user_count,
        "total_deposited": total_deposits,
        "pending_deposits": p_dep,
        "pending_withdrawals": p_with,
        "pending_kyc": p_kyc,
        "system_status": "ONLINE"
    }

@router.get("/users", response_model=List[dict])
async def list_users(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all registered users."""
    stmt = select(User).order_by(User.created_at.desc())
    result = await db.execute(stmt)
    users = result.scalars().all()
    return [{
        "id": u.id, 
        "email": u.email, 
        "tier": u.tier.value if hasattr(u.tier, 'value') else u.tier, 
        "status": u.status.value if hasattr(u.status, 'value') else u.status, 
        "kyc_status": u.kyc_status.value if hasattr(u.kyc_status, 'value') else u.kyc_status,
        "trading_balance": float(u.trading_balance or 0),
        "account_balance": float(u.account_balance or 0),
        "created_at": u.created_at.isoformat() if u.created_at else None
    } for u in users]

class UserStatusUpdateRequest(BaseModel):
    status: str # 'ACTIVE', 'SUSPENDED', or 'PENDING_VERIFICATION'

@router.patch("/users/{user_id}/status")
async def update_user_status(
    user_id: str,
    request: UserStatusUpdateRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Admin updates user account status (e.g. approving account or suspending user)."""
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    target_status = request.status.upper().strip()
    if target_status == "ACTIVE":
        user.status = UserStatus.ACTIVE
        
        # Send approval notification email to user
        email_content = create_email_template(
            title="Account Approved",
            message="Congratulations! Your account verification has been completed and your account has been approved by our team. You may now log in to your account and access all trading features.",
            code=None
        )
        background_tasks.add_task(
            send_email,
            user.email,
            "Account Approved — Prime Meridian Markets",
            email_content
        )
        
        # Create notification for user
        notification = Notification(
            id=str(uuid.uuid4()),
            user_id=user.id,
            type="SYSTEM",
            title="Account Approved",
            message="Your account registration has been approved. Welcome to Prime Meridian Markets!",
            is_read=False
        )
        db.add(notification)
        
    elif target_status == "SUSPENDED":
        user.status = UserStatus.SUSPENDED
    elif target_status == "PENDING_VERIFICATION":
        user.status = UserStatus.PENDING_VERIFICATION
    else:
        raise HTTPException(status_code=400, detail="Invalid status. Allowed values: ACTIVE, SUSPENDED, PENDING_VERIFICATION")

    await db.commit()
    return {"message": f"User status updated to {user.status.value}", "status": user.status.value}

class TopUpBalanceRequest(BaseModel):
    amount: float
    target: str = "both"  # "trading", "account", or "both"
    mode: str = "add"      # "add" or "set"
    description: Optional[str] = "Admin Balance Top Up"
    asset_symbol: str = "USD"

@router.patch("/users/{user_id}/balance")
async def top_up_user_balance(
    user_id: str,
    request: TopUpBalanceRequest,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Admin tops up or adjusts a user's trading balance and/or account equity."""
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    target = request.target.lower().strip()
    mode = request.mode.lower().strip()

    # Mapping:
    # "trading" in Admin UI updates user.account_balance (which controls Net Worth on User Dashboard)
    # "account" in Admin UI updates user.trading_balance (which controls Trading Balance / Available on User Side)
    # "both" updates both balances
    if mode == "add":
        if target in ("trading", "both"):
            user.account_balance = (user.account_balance or 0.0) + request.amount
        if target in ("account", "both"):
            user.trading_balance = (user.trading_balance or 0.0) + request.amount
        delta = request.amount
    elif mode == "set":
        if target in ("trading", "both"):
            user.account_balance = request.amount
        if target in ("account", "both"):
            user.trading_balance = request.amount
        delta = request.amount
    else:
        raise HTTPException(status_code=400, detail="Invalid mode. Use 'add' or 'set'.")

    # Record a transaction entry for auditing
    txn = Transaction(
        id=str(uuid.uuid4()),
        user_id=user.id,
        type=TransactionType.DEPOSIT if delta >= 0 else TransactionType.WITHDRAWAL,
        asset_symbol=request.asset_symbol.upper(),
        amount=delta,
        usd_amount=abs(delta),
        description=request.description or "Admin Balance Adjustment",
        reference_id=None,
        status="COMPLETED"
    )
    db.add(txn)

    # Note: No user notification sent as requested.

    await db.commit()

    return {
        "message": f"Successfully updated balance for user {user.email}",
        "trading_balance": user.trading_balance,
        "account_balance": user.account_balance,
    }

@router.get("/kyc/pending")
async def list_pending_kyc(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all users with pending KYC verification."""
    from app.models.user import KYCStatus
    stmt = select(User).where(User.kyc_status == KYCStatus.PENDING)
    result = await db.execute(stmt)
    users = result.scalars().all()
    return [{"id": u.id, "email": u.email, "username": u.username, "created_at": u.created_at} for u in users]

@router.get("/kyc/user/{user_id}/documents")
async def get_user_documents(user_id: str, db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """Get all documents uploaded by a specific user for review."""
    from app.models.document import Document
    stmt = select(Document).where(Document.user_id == user_id)
    result = await db.execute(stmt)
    docs = result.scalars().all()
    return docs

class KYCVerifyRequest(BaseModel):
    status: str # 'VERIFIED' or 'REJECTED'
    reason: Optional[str] = None

@router.post("/kyc/{user_id}/verify")
async def verify_user_kyc(
    user_id: str, 
    request: KYCVerifyRequest, 
    db: AsyncSession = Depends(get_db), 
    _ = Depends(require_admin)
):
    """Approve or Reject a user's KYC verification."""
    from app.models.user import KYCStatus
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if request.status == "VERIFIED":
        user.kyc_status = KYCStatus.VERIFIED
        user.kyc_rejection_reason = None
    elif request.status == "REJECTED":
        user.kyc_status = KYCStatus.REJECTED
        user.kyc_rejection_reason = request.reason
    else:
        raise HTTPException(status_code=400, detail="Invalid status. Use VERIFIED or REJECTED")
        
    await db.commit()
    return {"message": f"User KYC status updated to {request.status}"}

@router.post("/deposits/{deposit_id}/approve")
async def approve_deposit(
    deposit_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db), 
    _ = Depends(require_admin)
):
    """Admin approves a pending deposit."""
    stmt = select(Deposit).where(Deposit.id == deposit_id)
    result = await db.execute(stmt)
    deposit = result.scalar_one_or_none()
    
    if not deposit or deposit.status != DepositStatus.PENDING:
        raise HTTPException(status_code=400, detail="Invalid deposit or already processed")
        
    deposit.status = DepositStatus.CONFIRMED
    deposit.confirmed_at = datetime.utcnow()
    
    # Credit User
    stmt = select(User).where(User.id == deposit.user_id)
    u_result = await db.execute(stmt)
    user = u_result.scalar_one()
    
    usd_val = deposit.amount
    if deposit.asset_symbol in ["BTC", "ETH"]:
        # Get real-time market price for conversion
        try:
            price = await get_live_price(deposit.asset_symbol)
            usd_val = deposit.amount * price
        except Exception as e:
            # Log price fetch failure and use conservative fallback
            logger.error(f"Failed to fetch live price for {deposit.asset_symbol} in deposit {deposit.id}: {str(e)}")
            # Use conservative fallback prices to avoid over-crediting
            fallback_prices = {"BTC": 25000.0, "ETH": 1500.0}  # Documented conservative fallbacks
            usd_val = deposit.amount * fallback_prices.get(deposit.asset_symbol, 1.0)
            logger.warning(f"Using fallback price for {deposit.asset_symbol}: ${fallback_prices.get(deposit.asset_symbol, 1.0)}")
    
    user.account_balance += usd_val
    user.trading_balance += usd_val
    deposit.fiat_amount = usd_val
    
    # Record or Update Transaction
    tx_stmt = select(Transaction).where(
        Transaction.reference_id == deposit.id,
        Transaction.type == TransactionType.DEPOSIT
    )
    tx_result = await db.execute(tx_stmt)
    txn = tx_result.scalar_one_or_none()
    
    if txn:
        txn.status = "COMPLETED"
        txn.usd_amount = usd_val
    else:
        txn = Transaction(
            id=str(uuid.uuid4()),
            user_id=user.id,
            type=TransactionType.DEPOSIT,
            asset_symbol=deposit.asset_symbol,
            amount=deposit.amount,
            usd_amount=usd_val,
            description=f"Deposit {deposit.asset_symbol}",
            reference_id=deposit.id,
            status="COMPLETED"
        )
        db.add(txn)
    
    # Process referral commissions
    try:
        from app.services.referral_service import ReferralService
        from app.utils.ably import get_ably_client
        ably_client = get_ably_client()
        
        # Activate referral on first deposit
        await ReferralService.activate_referral(
            referred_user_id=user.id,
            db=db,
            ably_client=ably_client
        )
        
        # Process deposit commission
        await ReferralService.process_deposit_commission(
            referred_user_id=user.id,
            deposit_amount=usd_val,
            db=db,
            ably_client=ably_client
        )
    except Exception:
        # Log but don't fail deposit if referral processing fails
        logger.exception("Failed to process referral commission")
        
    # Create notification for the user
    notification_id = str(uuid.uuid4())
    notification = Notification(
        id=notification_id,
        user_id=user.id,
        type="DEPOSIT",
        title="Deposit Approved",
        message=f"Your deposit with the amount {deposit.amount} {deposit.asset_symbol} has completed and balance updated.",
        is_read=False
    )
    db.add(notification)
    
    # Broadcast notification
    try:
        if 'ably_client' not in locals() or ably_client is None:
            from app.utils.ably import get_ably_client
            ably_client = get_ably_client()
        if ably_client:
            channel = ably_client.channels.get(f"notifications:{user.id}")
            await channel.publish("new_notification", {
                "id": notification.id,
                "type": notification.type,
                "title": notification.title,
                "message": notification.message,
                "is_read": notification.is_read,
                "link": None,
                "created_at": datetime.utcnow().isoformat()
            })
    except Exception as e:
        logger.error(f"Failed to broadcast notification: {e}")
    
    # Send email to the user
    from app.utils.email import send_email, create_email_template
    email_content = create_email_template(
        title="Deposit Approved",
        message="Balance or deposit has been received and balance updated. You can now trade and enjoy broker services.",
        code=None
    )
    background_tasks.add_task(
        send_email,
        user.email,
        "Deposit Approved - Prime Meridian Markets",
        email_content
    )
    
    await db.commit()
    return {"message": "Deposit approved and user credited"}

@router.post("/withdrawals/{withdrawal_id}/approve")
async def approve_withdrawal(
    withdrawal_id: str,
    db: AsyncSession = Depends(get_db), 
    _ = Depends(require_admin)
):
    """Admin approves a pending withdrawal."""
    stmt = select(Withdrawal).where(Withdrawal.id == withdrawal_id).with_for_update()
    result = await db.execute(stmt)
    withdrawal = result.scalar_one_or_none()
    
    if not withdrawal or withdrawal.status not in [WithdrawalStatus.PENDING_APPROVAL, WithdrawalStatus.PROCESSING]:
        raise HTTPException(status_code=400, detail="Invalid withdrawal or already processed")
        
    withdrawal.status = WithdrawalStatus.COMPLETED
    withdrawal.approved_at = withdrawal.approved_at or datetime.utcnow()
    withdrawal.completed_at = datetime.utcnow()

    tx_stmt = select(Transaction).where(
        Transaction.reference_id == withdrawal.id,
        Transaction.type == TransactionType.WITHDRAWAL,
    )
    tx_res = await db.execute(tx_stmt)
    orig_tx = tx_res.scalar_one_or_none()
    if orig_tx:
        orig_tx.status = "COMPLETED"
    
    await db.commit()
    return {"message": "Withdrawal approved and completed"}


class ReverseWithdrawalRequest(BaseModel):
    reason: Optional[str] = None


async def _reverse_withdrawal_impl(
    withdrawal_id: str,
    reason: Optional[str],
    background_tasks: BackgroundTasks,
    db: AsyncSession,
):
    """Reverse/reject a withdrawal, refund the deducted USD value, and notify the user by email."""
    stmt = select(Withdrawal).where(Withdrawal.id == withdrawal_id).with_for_update()
    result = await db.execute(stmt)
    withdrawal = result.scalar_one_or_none()

    if not withdrawal:
        raise HTTPException(status_code=404, detail="Withdrawal not found")

    if withdrawal.status in [WithdrawalStatus.REJECTED, WithdrawalStatus.CANCELLED]:
        raise HTTPException(status_code=400, detail="Withdrawal has already been reversed or cancelled")

    u_stmt = select(User).where(User.id == withdrawal.user_id).with_for_update()
    u_result = await db.execute(u_stmt)
    user = u_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    tx_stmt = select(Transaction).where(
        Transaction.reference_id == withdrawal.id,
        Transaction.type == TransactionType.WITHDRAWAL,
    )
    tx_res = await db.execute(tx_stmt)
    orig_tx = tx_res.scalar_one_or_none()

    if orig_tx and orig_tx.usd_amount is not None:
        usd_value = abs(float(orig_tx.usd_amount))
    else:
        usd_rate = 95000.0 if withdrawal.asset_symbol == "BTC" else 1.0
        usd_value = float(withdrawal.amount) * usd_rate

    clean_reason = (reason or "").strip() or "Withdrawal request could not be processed."

    user.trading_balance = (user.trading_balance or 0.0) + usd_value
    user.account_balance = (user.account_balance or 0.0) + usd_value

    withdrawal.status = WithdrawalStatus.REJECTED
    withdrawal.rejection_reason = clean_reason
    withdrawal.confirmation_token = None

    if orig_tx:
        orig_tx.status = "REVERSED"

    notification = Notification(
        id=str(uuid.uuid4()),
        user_id=user.id,
        type="WITHDRAWAL",
        title="Withdrawal Reversed",
        message=(
            f"Your withdrawal of {withdrawal.amount} {withdrawal.asset_symbol} (${usd_value:,.2f} USD) "
            f"has been reversed and returned to your account balance. Reason: {clean_reason}"
        ),
        is_read=False,
        created_at=datetime.utcnow(),
    )
    db.add(notification)

    await db.commit()

    safe_reason = html.escape(clean_reason).replace("\n", "<br/>")
    email_message = (
        f"Hello,<br/><br/>"
        f"Your withdrawal request of <b>{withdrawal.amount} {withdrawal.asset_symbol}</b> "
        f"(<b>${usd_value:,.2f} USD</b>) has been reversed and the full amount has been returned to your trading balance.<br/><br/>"
        f'<div style="background-color: #f4f4f5; border-left: 4px solid #D4AF37; padding: 14px; border-radius: 4px; margin: 16px 0;">'
        f'<b>Reason:</b><br/>{safe_reason}'
        f"</div><br/>"
        f"Your updated trading balance is now <b>${user.trading_balance:,.2f} USD</b>.<br/><br/>"
        f"If you have any questions, please contact support."
    )
    email_html = create_email_template(
        title="Withdrawal Reversed & Refunded",
        message=email_message,
        code=None,
        escape_html=False,
    )
    background_tasks.add_task(
        send_email,
        user.email,
        "Withdrawal Reversed & Refunded - Prime Meridian Markets",
        email_html,
    )

    return {
        "message": "Withdrawal reversed, funds returned, and notification email sent",
        "refunded_usd": usd_value,
        "reason": clean_reason,
        "trading_balance": user.trading_balance,
        "account_balance": user.account_balance,
    }


@router.post("/withdrawals/{withdrawal_id}/reverse")
async def reverse_withdrawal(
    withdrawal_id: str,
    background_tasks: BackgroundTasks,
    payload: Optional[ReverseWithdrawalRequest] = Body(default=None),
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin),
):
    """Admin reverses a withdrawal with a reason, refunds the user, and sends an email."""
    return await _reverse_withdrawal_impl(
        withdrawal_id,
        payload.reason if payload else None,
        background_tasks,
        db,
    )


@router.post("/withdrawals/{withdrawal_id}/reject")
async def reject_withdrawal(
    withdrawal_id: str,
    background_tasks: BackgroundTasks,
    payload: Optional[ReverseWithdrawalRequest] = Body(default=None),
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin),
):
    """Admin rejects/reverses a withdrawal with a reason, refunds the user, and sends an email."""
    return await _reverse_withdrawal_impl(
        withdrawal_id,
        payload.reason if payload else None,
        background_tasks,
        db,
    )

@router.get("/mining/subscriptions")
async def get_mining_subscriptions(
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_read_db),
    _ = Depends(require_admin)
):
    """List mining subscriptions for admin review."""
    stmt = select(MiningSubscription, MiningPlan, User.email).join(
        MiningPlan, MiningSubscription.plan_id == MiningPlan.id
    ).join(User, MiningSubscription.user_id == User.id)
    
    if status:
        stmt = stmt.where(MiningSubscription.status == status)
        
    result = await db.execute(stmt)
    rows = result.all()
    
    return [
        {
            "id": s.id,
            "user_email": email,
            "plan_name": p.name,
            "amount": p.price,
            "status": s.status,
            "created_at": s.created_at
        } for s, p, email in rows
    ]

@router.post("/mining/subscriptions/{sub_id}/approve")
async def approve_mining_subscription(
    sub_id: str,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Approve a pending mining subscription and start the mining period."""
    # First get the subscription, plan, and user
    stmt = select(MiningSubscription, MiningPlan, User).join(
        MiningPlan, MiningSubscription.plan_id == MiningPlan.id
    ).join(User, MiningSubscription.user_id == User.id).where(
        MiningSubscription.id == sub_id
    )
    
    result = await db.execute(stmt)
    row = result.one_or_none()
    
    if not row:
        raise HTTPException(status_code=404, detail="Subscription not found")
    
    sub, plan, user = row
    
    if sub.status != MiningStatus.PENDING:
        raise HTTPException(status_code=400, detail="Subscription not pending")
    
    # Verify payment was received - check for a confirmed deposit from this user
    # matching or exceeding the plan price (use fiat_amount for USD comparison)
    payment_stmt = select(Deposit).where(
        Deposit.user_id == user.id,
        Deposit.status == DepositStatus.CONFIRMED,
        Deposit.fiat_amount.isnot(None),  # Explicitly handle NULL fiat_amount
        Deposit.fiat_amount >= plan.price  # Use USD equivalent for comparison
    ).order_by(Deposit.created_at.desc()).limit(1)
    
    payment_result = await db.execute(payment_stmt)
    payment = payment_result.scalar_one_or_none()
    
    if not payment:
        raise HTTPException(
            status_code=400, 
            detail="No confirmed payment found. Please verify payment before approving."
        )
    
    # Payment verified - activate subscription
    sub.status = MiningStatus.ACTIVE
    sub.start_date = datetime.utcnow()
    sub.end_date = sub.start_date + timedelta(days=plan.duration_days)
    
    await db.commit()
    return {"message": "Subscription approved. Mining has started."}

@router.get("/subscriptions")
async def list_user_subscriptions(
    status: Optional[str] = "PENDING",
    db: AsyncSession = Depends(get_read_db),
    _ = Depends(require_admin)
):
    """List general user subscriptions for admin review."""
    stmt = select(UserSubscription, SubscriptionPlan, User.email).join(
        SubscriptionPlan, UserSubscription.plan_id == sa.cast(SubscriptionPlan.id, sa.String)
    ).join(User, UserSubscription.user_id == sa.cast(User.id, sa.String))
    
    if status:
        stmt = stmt.where(UserSubscription.status == status)
        
    result = await db.execute(stmt)
    rows = result.all()
    
    return [
        {
            "id": s.id,
            "user_email": email,
            "plan_id": p.id,
            "plan_name": p.name,
            "price": p.price,
            "status": s.status,
            "created_at": s.started_at
        } for s, p, email in rows
    ]

@router.post("/subscriptions/{sub_id}/approve")
async def approve_user_subscription(
    sub_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    days: int = Query(30, description="Subscription duration in days"),
    _ = Depends(require_admin)
):
    """Approve a pending subscription request and unlock user features/tier."""
    stmt = select(UserSubscription, User, SubscriptionPlan).join(
        User, sa.cast(UserSubscription.user_id, sa.String) == sa.cast(User.id, sa.String)
    ).join(
        SubscriptionPlan, sa.cast(UserSubscription.plan_id, sa.String) == sa.cast(SubscriptionPlan.id, sa.String)
    ).where(UserSubscription.id == sub_id)
    
    result = await db.execute(stmt)
    row = result.one_or_none()
    
    if not row:
        raise HTTPException(status_code=404, detail="Subscription request not found")
        
    sub, user, plan = row
    
    if sub.status != "PENDING":
        raise HTTPException(status_code=400, detail="Subscription is not in pending state")
        
    # 1. Update Subscription Status
    sub.status = "ACTIVE"
    sub.started_at = datetime.utcnow()
    sub.expires_at = datetime.utcnow() + timedelta(days=days)
    
    # 2. Resolve plan tier and check for downgrade
    from app.models.user import UserTier
    
    # Get the canonical tier from the plan (strict source of truth)
    # Validate plan.tier is not None and is a string before calling .upper()
    if plan.tier is None or not isinstance(plan.tier, str):
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid plan tier. Must be one of: {list(TIER_RANKING.keys())}"
        )
    
    plan_tier = plan.tier.upper()
    
    # Validate plan tier is a valid UserTier
    if plan_tier not in TIER_RANKING:
        raise HTTPException(
            status_code=400, 
            detail=f"Invalid plan tier '{plan_tier}'. Must be one of: {list(TIER_RANKING.keys())}"
        )
    
    # Get current user tier ranking
    current_tier_rank = TIER_RANKING.get(user.tier.value, 0)
    new_tier_rank = TIER_RANKING[plan_tier]
    
    # Prevent downgrades
    if new_tier_rank < current_tier_rank:
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot approve subscription that would downgrade user from {user.tier.value} (rank {current_tier_rank}) to {plan_tier} (rank {new_tier_rank})."
        )
    
    # Update user tier using strict mapping
    if plan_tier == "PRIME_MASTER":
        user.tier = UserTier.PRIME_MASTER
    elif plan_tier == "ELITE":
        user.tier = UserTier.ELITE
    elif plan_tier == "PRO":
        user.tier = UserTier.PRO
    elif plan_tier == "BASIC":
        user.tier = UserTier.BASIC
    else:
        raise HTTPException(
            status_code=400, 
            detail=f"Unsupported plan tier: {plan_tier}"
        )
        
    # 3. Update related Transaction status
    tx_stmt = select(Transaction).where(
        Transaction.reference_id == sub.id,
        Transaction.type == TransactionType.SUBSCRIPTION_REQUEST
    )
    tx_result = await db.execute(tx_stmt)
    tx = tx_result.scalar_one_or_none()
    
    # Send system notification
    notification = Notification(
        id=str(uuid.uuid4()),
        user_id=user.id,
        type="SUBSCRIPTION",
        title="Subscription Approved",
        message=f"Your {plan.name} subscription is now active! Your plan will expire on {expiry_date}.",
        is_read=False
    )
    db.add(notification)
    
    # Broadcast notification
    try:
        if 'ably_client' not in locals():
            from app.utils.ably import get_ably_client
            ably_client = get_ably_client()
        channel = ably_client.channels.get(f"notifications:{user.id}")
        await channel.publish("new_notification", {
            "id": notification.id,
            "type": notification.type,
            "title": notification.title,
            "message": notification.message,
            "is_read": notification.is_read,
            "link": None,
            "created_at": datetime.utcnow().isoformat()
        })
    except Exception as e:
        logger.error(f"Failed to broadcast notification: {e}")
    
    # 4. Send activation email to user
    from app.utils.email import send_email, create_email_template
    expiry_date = sub.expires_at.strftime("%B %d, %Y")
    email_content = create_email_template(
        title="Subscription Activated",
        message=f"Your {plan.name} subscription is now active! Your plan will expire on {expiry_date}. Enjoy all the premium features.",
        code=None
    )
    background_tasks.add_task(
        send_email,
        user.email,
        f"Your {plan.name} Plan is Now Active - Prime Meridian Markets",
        email_content
    )
    
    return {"message": f"Subscription approved. User tier updated to {user.tier}.", "expires_at": sub.expires_at}

@router.post("/subscriptions/{sub_id}/decline")
async def decline_user_subscription(
    sub_id: str,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Decline a pending subscription request."""
    stmt = select(UserSubscription).where(UserSubscription.id == sub_id)
    result = await db.execute(stmt)
    sub = result.scalar_one_or_none()
    
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription request not found")
    
    # Only allow declining subscriptions with PENDING status
    if sub.status != "PENDING":
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot decline subscription with status '{sub.status}'. Only PENDING subscriptions can be declined."
        )
        
    sub.status = "REJECTED"
    
    # Update related Transaction
    tx_stmt = select(Transaction).where(
        Transaction.reference_id == sub.id,
        Transaction.type == TransactionType.SUBSCRIPTION_REQUEST
    )
    tx_result = await db.execute(tx_stmt)
    tx = tx_result.scalar_one_or_none()
    if tx:
        tx.status = "REJECTED"

    await db.commit()
    return {"message": "Subscription request declined"}


class MiningSettingsUpdateRequest(BaseModel):
    wallet_id: str
    qr_code_url: Optional[str] = None

@router.post("/mining/settings")
async def update_mining_settings(
    request: MiningSettingsUpdateRequest,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Update admin wallet settings for mining payments."""
    settings = {
        "mining_wallet_id": request.wallet_id,
        "mining_wallet_qr": request.qr_code_url
    }
    
    for key, value in settings.items():
        if value is None: continue
        stmt = select(SystemSettings).where(SystemSettings.key == key)
        result = await db.execute(stmt)
        record = result.scalar_one_or_none()
        
        if record:
            record.value = value
        else:
            db.add(SystemSettings(id=str(uuid.uuid4()), key=key, value=value))
            
    await db.commit()
    return {"message": "Mining settings updated successfully"}


class DepositAddressCreateRequest(BaseModel):
    asset: str
    network: str
    address: str
    qrCodeUrl: str
    minDeposit: float = 0.0
    fee: float = 0.0


class DepositAddressUpdateRequest(BaseModel):
    asset: Optional[str] = None
    network: Optional[str] = None
    address: Optional[str] = None
    qrCodeUrl: Optional[str] = None
    minDeposit: Optional[float] = None
    fee: Optional[float] = None
    is_active: Optional[bool] = None


@router.post("/deposit-addresses")
async def create_deposit_address(
    request: DepositAddressCreateRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin),
):
    """Create a new admin-configured deposit address."""
    new_id = str(uuid.uuid4())
    deposit_address = DepositAddress(
        id=new_id,
        asset=request.asset.upper().strip(),
        network=request.network.upper().strip(),
        address=request.address.strip(),
        qr_code_url=request.qrCodeUrl.strip(),
        min_deposit=float(request.minDeposit or 0.0),
        fee=float(request.fee or 0.0),
        is_active=True,
    )

    db.add(deposit_address)
    await db.commit()

    return {
        "id": deposit_address.id,
        "asset": deposit_address.asset,
        "network": deposit_address.network,
        "address": deposit_address.address,
        "qrCodeUrl": deposit_address.qr_code_url,
        "minDeposit": deposit_address.min_deposit,
        "fee": deposit_address.fee,
        "is_active": deposit_address.is_active,
    }


@router.put("/deposit-addresses/{deposit_address_id}")
async def update_deposit_address(
    deposit_address_id: str,
    request: DepositAddressUpdateRequest,
    db: AsyncSession = Depends(get_db),
    _=Depends(require_admin),
):
    """Update an admin-configured deposit address."""
    stmt = select(DepositAddress).where(DepositAddress.id == deposit_address_id)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()

    if not row:
        raise HTTPException(status_code=404, detail="Deposit address not found")

    if request.asset is not None:
        row.asset = request.asset.upper().strip()
    if request.network is not None:
        row.network = request.network.upper().strip()
    if request.address is not None:
        row.address = request.address.strip()
    if request.qrCodeUrl is not None:
        row.qr_code_url = request.qrCodeUrl.strip()
    if request.minDeposit is not None:
        row.min_deposit = float(request.minDeposit)
    if request.fee is not None:
        row.fee = float(request.fee)
    if request.is_active is not None:
        row.is_active = bool(request.is_active)

    await db.commit()

    return {
        "id": row.id,
        "asset": row.asset,
        "network": row.network,
        "address": row.address,
        "qrCodeUrl": row.qr_code_url,
        "minDeposit": row.min_deposit,
        "fee": row.fee,
        "is_active": row.is_active,
    }


@router.get("/deposit-addresses")
async def list_deposit_addresses(
    db: AsyncSession = Depends(get_read_db),
    _=Depends(require_admin),
):
    """List all configured deposit addresses."""
    stmt = select(DepositAddress).order_by(DepositAddress.created_at.desc())
    result = await db.execute(stmt)
    rows = result.scalars().all()

    return [
        {
            "id": r.id,
            "asset": r.asset,
            "network": r.network,
            "address": r.address,
            "qrCodeUrl": r.qr_code_url,
            "minDeposit": r.min_deposit,
            "fee": r.fee,
            "is_active": r.is_active,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
        for r in rows
    ]


@router.get("/deposits", response_model=List[dict])
async def list_all_deposits(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all user deposits for admin review."""
    stmt = select(Deposit, User.email).join(User, Deposit.user_id == User.id).order_by(Deposit.created_at.desc())
    result = await db.execute(stmt)
    rows = result.all()
    return [
        {
            "id": d.id,
            "user_id": d.user_id,
            "user_email": email,
            "asset_symbol": d.asset_symbol,
            "amount": d.amount,
            "fiat_amount": d.fiat_amount,
            "status": d.status,
            "blockchain_network": d.blockchain_network,
            "transaction_hash": d.transaction_hash,
            "proof_url": d.proof_url,
            "created_at": d.created_at
        } for d, email in rows
    ]


@router.get("/withdrawals", response_model=List[dict])
async def list_all_withdrawals(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all user withdrawals for admin review."""
    stmt = select(Withdrawal, User.email).join(User, Withdrawal.user_id == User.id).order_by(Withdrawal.created_at.desc())
    result = await db.execute(stmt)
    rows = result.all()
    return [
        {
            "id": w.id,
            "user_id": w.user_id,
            "user_email": email,
            "asset_symbol": w.asset_symbol,
            "amount": w.amount,
            "fee": w.fee,
            "net_amount": w.net_amount,
            "destination_address": w.destination_address,
            "blockchain_network": w.blockchain_network,
            "status": w.status,
            "created_at": w.created_at
        } for w, email in rows
    ]


@router.get("/transactions", response_model=List[dict])
async def list_all_transactions(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all platform transactions for audit."""
    stmt = select(Transaction, User.email).join(User, Transaction.user_id == User.id).order_by(Transaction.created_at.desc())
    result = await db.execute(stmt)
    rows = result.all()
    return [
        {
            "id": t.id,
            "user_email": email,
            "type": t.type,
            "asset_symbol": t.asset_symbol,
            "amount": t.amount,
            "usd_amount": t.usd_amount,
            "status": t.status,
            "created_at": t.created_at,
            "reference_id": t.reference_id
        } for t, email in rows
    ]


@router.get("/orders", response_model=List[dict])
async def list_all_orders(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all execution trades (orders) for monitoring."""
    stmt = select(ExecutionTrade, User.email).join(User, ExecutionTrade.user_id == User.id).order_by(ExecutionTrade.created_at.desc())
    result = await db.execute(stmt)
    rows = result.all()
    return [
        {
            "id": t.id,
            "user_email": email,
            "symbol": t.symbol,
            "side": t.side,
            "quantity": t.quantity,
            "price": t.price,
            "created_at": t.created_at
        } for t, email in rows
    ]


@router.get("/assets", response_model=List[dict])
async def list_assets(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all configured assets."""
    stmt = select(Asset).order_by(Asset.symbol)
    result = await db.execute(stmt)
    assets = result.scalars().all()
    return [
        {
            "id": a.id,
            "symbol": a.symbol,
            "name": a.name,
            "price": a.current_price,
            "change24h": a.price_change_percentage_24h,
            "is_enabled": a.is_active
        } for a in assets
    ]


@router.patch("/assets/{asset_id}/toggle")
async def toggle_asset(asset_id: str, is_enabled: bool, db: AsyncSession = Depends(get_db), _ = Depends(require_admin)):
    """Toggle asset active status."""
    stmt = update(Asset).where(Asset.id == asset_id).values(is_active=is_enabled)
    await db.execute(stmt)
    await db.commit()
    return {"message": f"Asset {'enabled' if is_enabled else 'disabled'}"}


class AssetCreateRequest(BaseModel):
    symbol: str
    name: str

@router.post("/assets")
async def create_asset(request: AssetCreateRequest, db: AsyncSession = Depends(get_db), _ = Depends(require_admin)):
    """Add a new tradable asset."""
    asset = Asset(
        id=str(uuid.uuid4()),
        symbol=request.symbol.upper(),
        name=request.name,
        is_active=True
    )
    db.add(asset)
    await db.commit()
    return {"message": "Asset added successfully"}


@router.get("/settings")
async def get_all_settings(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """Retrieve all system settings."""
    stmt = select(SystemSettings)
    result = await db.execute(stmt)
    settings = result.scalars().all()
    return {s.key: s.value for s in settings}


@router.patch("/settings")
async def update_settings(settings_dict: dict, db: AsyncSession = Depends(get_db), _ = Depends(require_admin)):
    """Batch update or insert system settings."""
    for key, value in settings_dict.items():
        # Check if setting exists
        stmt = select(SystemSettings).where(SystemSettings.key == key)
        result = await db.execute(stmt)
        record = result.scalar_one_or_none()
        
        if record:
            record.value = str(value)
        else:
            # Create new setting if it doesn't exist
            db.add(SystemSettings(id=str(uuid.uuid4()), key=key, value=str(value)))
            
    await db.commit()
    return {"message": "Settings updated successfully"}

@router.get("/positions")
async def list_all_positions(db: AsyncSession = Depends(get_read_db), _ = Depends(require_admin)):
    """List all global open positions with live PNL."""
    stmt = select(Position, User.email).join(User, Position.user_id == User.id).where(Position.status == PositionStatus.OPEN).order_by(Position.created_at.desc())
    result = await db.execute(stmt)
    rows = result.all()
    
    positions = []
    for pos, email in rows:
        live_price = await get_live_price(pos.symbol)
        
        if pos.side == OrderSide.BUY:
            pnl = (live_price - pos.entry_price) * pos.quantity
        else:
            pnl = (pos.entry_price - live_price) * pos.quantity
            
        pnl_percent = (pnl / pos.margin) * 100 if pos.margin > 0 else 0
        
        positions.append({
            "id": pos.id,
            "user_email": email,
            "symbol": pos.symbol,
            "side": pos.side.value,
            "quantity": float(pos.quantity),
            "entry_price": float(pos.entry_price),
            "current_price": float(live_price),
            "leverage": float(pos.leverage),
            "margin": float(pos.margin),
            "pnl": float(pnl),
            "pnl_percent": float(pnl_percent),
            "created_at": pos.created_at.isoformat()
        })
        
    return positions


@router.patch("/positions/{position_id}/close")
async def admin_close_position(
    position_id: str,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Admin forcefully closes a user's open position."""
    stmt = select(Position).where(Position.id == position_id, Position.status == PositionStatus.OPEN)
    result = await db.execute(stmt)
    pos = result.scalar_one_or_none()
    
    if not pos:
        raise HTTPException(status_code=404, detail="Open position not found")
        
    # Get user
    u_stmt = select(User).where(User.id == pos.user_id)
    u_result = await db.execute(u_stmt)
    user = u_result.scalar_one()
    
    live_price = await get_live_price(pos.symbol)
    
    if pos.side == OrderSide.BUY:
        pnl = (live_price - pos.entry_price) * pos.quantity
    else:
        pnl = (pos.entry_price - live_price) * pos.quantity
        
    # Apply the PNL to balances
    user.trading_balance += pnl
    user.account_balance += pnl
    
    pos.status = PositionStatus.CLOSED
    pos.closed_price = live_price
    pos.closed_at = datetime.utcnow()
    pos.pnl = pnl
    
    txn = Transaction(
        id=str(uuid.uuid4()),
        user_id=user.id,
        type=TransactionType.TRADE,
        asset_symbol="USD",
        amount=pnl,
        usd_amount=pnl,
        description=f"Admin Force Closed {pos.symbol} {pos.side.value} (PNL: {pnl:.2f})",
        reference_id=pos.id,
        status="COMPLETED"
    )
    db.add(txn)
    
    await db.commit()
    return {"message": "Position force closed successfully", "pnl": pnl}


class GenerateTransactionRequest(BaseModel):
    user_id: str
    types: List[str]  # List of: DEPOSIT, WITHDRAWAL, EARNINGS, STAKING_REWARD, MINING_REWARD, CREDIT, DEBIT
    amount: float  # Total amount in USD
    asset_symbol: str = "USD"
    description: Optional[str] = None
    start_date: str  # ISO format date string e.g. "2026-07-06"
    end_date: str    # ISO format date string e.g. "2026-08-17"

@router.post("/generate-transaction")
async def generate_transaction(
    request: GenerateTransactionRequest,
    db: AsyncSession = Depends(get_db),
    _ = Depends(require_admin)
):
    """Admin generates realistic daily transaction history for a user.

    - Spreads 1 transaction per day across the start_date -> end_date range
    - Breaks the total USD amount across all daily transactions
    - Converts to the selected asset using live market price
    - Assigns realistic daily timestamps (random time each day)
    - Supports EARNINGS, MINING_REWARD, STAKING_REWARD, DEPOSIT, WITHDRAWAL, CREDIT, DEBIT
    """
    import random

    # Validate user
    stmt = select(User).where(User.id == request.user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if request.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")

    valid_types = {"DEPOSIT", "WITHDRAWAL", "EARNINGS", "STAKING_REWARD", "MINING_REWARD", "CREDIT", "DEBIT"}
    invalid = set(request.types) - valid_types
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid type(s): {', '.join(invalid)}")
    if not request.types:
        raise HTTPException(status_code=400, detail="At least one transaction type is required")

    # Parse date range
    try:
        start_dt = datetime.fromisoformat(request.start_date)
        end_dt = datetime.fromisoformat(request.end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use ISO format (YYYY-MM-DD).")

    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="End date must be after or equal to start date")

    # Calculate days in range (inclusive)
    total_days = max(1, (end_dt.date() - start_dt.date()).days + 1)
    
    # If same day selected (e.g. 08/18/2026 to 08/18/2026), generate 1 transaction per type (1 single transaction if 1 type)
    if start_dt.date() == end_dt.date():
        target_tx_count = max(1, len(request.types))
    else:
        target_tx_count = min(total_days, 60)
        target_tx_count = max(target_tx_count, len(request.types))

    # Evenly pick distinct days across the range
    days_list = [start_dt + timedelta(days=i) for i in range(total_days)]
    if len(days_list) > target_tx_count:
        step = len(days_list) / target_tx_count
        selected_days = [days_list[int(i * step)] for i in range(target_tx_count)]
    else:
        selected_days = days_list

    # Generate 1 realistic timestamp per selected day (random hour between 08:00 and 22:00)
    timestamps = []
    for d in selected_days:
        random_hour = random.randint(8, 22)
        random_minute = random.randint(0, 59)
        random_second = random.randint(0, 59)
        timestamps.append(d.replace(hour=random_hour, minute=random_minute, second=random_second))
    timestamps.sort()

    # Get live price for currency conversion
    asset = request.asset_symbol.upper()
    asset_price = 1.0  # Default for USD/stablecoins
    if asset not in ("USD", "USDT", "USDC", "BUSD", "DAI"):
        try:
            asset_price = await get_live_price(asset)
        except Exception as e:
            logger.error(f"Failed to fetch live price for {asset}: {e}")
            fallback = {"BTC": 100000.0, "ETH": 3500.0, "BNB": 600.0, "SOL": 150.0, "XRP": 0.60}
            asset_price = fallback.get(asset, 1.0)

    # Total amount in asset units
    total_asset_amount = request.amount / asset_price

    # Break total into random sub-amounts
    raw_weights = [random.uniform(0.5, 1.5) for _ in range(target_tx_count)]
    weight_sum = sum(raw_weights)
    sub_amounts = [(w / weight_sum) * total_asset_amount for w in raw_weights]

    # Round to sensible precision
    if asset in ("BTC",):
        sub_amounts = [round(a, 8) for a in sub_amounts]
    elif asset in ("ETH", "BNB", "SOL"):
        sub_amounts = [round(a, 6) for a in sub_amounts]
    else:
        sub_amounts = [round(a, 2) for a in sub_amounts]

    # Adjust last amount to compensate for rounding drift
    drift = total_asset_amount - sum(sub_amounts)
    sub_amounts[-1] = round(sub_amounts[-1] + drift, 8)

    # Distribute selected types across transactions (round robin / shuffle)
    type_assignments = []
    for i in range(target_tx_count):
        type_assignments.append(request.types[i % len(request.types)])
    random.shuffle(type_assignments)

    # Create transactions
    created_transactions = []
    total_balance_delta = 0.0

    for i in range(target_tx_count):
        tx_type = type_assignments[i]
        tx_asset_amount = sub_amounts[i]
        tx_usd_amount = round(tx_asset_amount * asset_price, 2)
        tx_timestamp = timestamps[i]

        # Map type to DB enum and balance direction
        if tx_type in ("DEPOSIT", "CREDIT", "EARNINGS", "STAKING_REWARD", "MINING_REWARD"):
            if tx_type == "STAKING_REWARD":
                db_type = TransactionType.STAKING_REWARD
            elif tx_type == "MINING_REWARD":
                db_type = TransactionType.MINING_REWARD
            elif tx_type == "EARNINGS":
                db_type = TransactionType.INVESTMENT_RETURN
            else:
                db_type = TransactionType.DEPOSIT

            stored_amount = abs(tx_asset_amount)
            balance_delta = tx_usd_amount
        else:
            db_type = TransactionType.WITHDRAWAL
            stored_amount = -abs(tx_asset_amount)
            balance_delta = -tx_usd_amount

        # Build description
        if request.description:
            desc = request.description
        else:
            desc_map = {
                "DEPOSIT": f"Deposit {asset}",
                "WITHDRAWAL": f"Withdrawal {asset}",
                "EARNINGS": f"Daily Investment Earnings {asset}",
                "STAKING_REWARD": f"Staking Payout {asset}",
                "MINING_REWARD": f"Mining Payout {asset}",
                "CREDIT": f"Account Credit {asset}",
                "DEBIT": f"Account Debit {asset}",
            }
            desc = desc_map.get(tx_type, f"Transaction {asset}")

        txn = Transaction(
            id=str(uuid.uuid4()),
            user_id=user.id,
            type=db_type,
            asset_symbol=asset,
            amount=stored_amount,
            usd_amount=tx_usd_amount,
            description=desc,
            reference_id=None,
            status="COMPLETED"
        )
        txn.created_at = tx_timestamp
        db.add(txn)

        total_balance_delta += balance_delta
        created_transactions.append({
            "id": txn.id,
            "type": tx_type,
            "amount": stored_amount,
            "usd_amount": tx_usd_amount,
            "asset_symbol": asset,
            "description": desc,
            "status": "COMPLETED",
            "created_at": tx_timestamp.isoformat(),
        })

    # Update user balances with net effect
    user.account_balance = (user.account_balance or 0) + total_balance_delta
    user.trading_balance = (user.trading_balance or 0) + total_balance_delta

    await db.commit()

    return {
        "message": f"{len(created_transactions)} transaction(s) generated successfully across {total_days} day(s)",
        "transactions": created_transactions,
        "asset_price_used": asset_price,
        "total_asset_amount": total_asset_amount,
        "new_account_balance": user.account_balance,
        "new_trading_balance": user.trading_balance,
    }
