from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import List, Optional
from datetime import datetime, timedelta
import re
import uuid
import logging

logger = logging.getLogger(__name__)

from app.database import get_db
from app.models.user import User
from app.models.finance import Withdrawal, WithdrawalStatus, Transaction, TransactionType, Deposit, DepositStatus
from app.utils.auth import get_current_user
from app.services.email import EmailService
from pydantic import BaseModel
from app.core.rate_limit import limiter

router = APIRouter(prefix="/api/v1/withdrawals", tags=["withdrawals"])

MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL = 100.0

FALLBACK_USD_PRICES = {
    "BTC": 95000.0,
    "ETH": 3500.0,
    "SOL": 200.0,
    "BNB": 600.0,
    "TRX": 0.20,
    "LTC": 100.0,
    "XRP": 2.0,
}


def validate_wallet_address(network: Optional[str], address: str) -> None:
    """Validate destination address format against the chosen blockchain network."""
    addr = (address or "").strip()
    net = (network or "").upper().strip()

    if not addr:
        raise HTTPException(status_code=400, detail="Destination wallet address is required.")

    is_trc20 = bool(re.match(r"^T[1-9A-HJ-NP-Za-km-z]{33}$", addr))
    is_evm = bool(re.match(r"^0x[a-fA-F0-9]{40}$", addr))
    is_btc = bool(re.match(r"^(1[a-km-zA-HJ-NP-Z1-9]{25,34}|3[a-km-zA-HJ-NP-Z1-9]{25,34}|bc1[a-zA-HJ-NP-Z0-9]{25,62})$", addr))
    is_sol = bool(re.match(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$", addr)) and not addr.startswith("0x")
    is_ltc = bool(re.match(r"^([LM3][a-km-zA-HJ-NP-Z1-9]{26,33}|ltc1[a-z0-9]{39,59})$", addr))
    is_xrp = bool(re.match(r"^r[1-9A-HJ-NP-Za-km-z]{24,34}$", addr))

    def wrong_network_hint() -> str:
        if is_evm:
            return "That looks like an ERC20/BEP20 (0x...) address"
        if is_trc20:
            return "That looks like a TRC20/TRON (T...) address"
        if is_btc:
            return "That looks like a Bitcoin address"
        if is_xrp:
            return "That looks like an XRP (r...) address"
        return "The address format is invalid"

    if "TRC20" in net or net == "TRON":
        if not is_trc20:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not a TRC20/TRON address. TRC20/TRON addresses start with 'T' and are 34 characters long.",
            )
    elif "ERC20" in net or "BEP20" in net or net == "ETHEREUM":
        if not is_evm:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not an {net} address. {net} addresses must start with '0x' followed by 40 hex characters.",
            )
    elif "BITCOIN" in net or net == "BTC":
        if not is_btc:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not a Bitcoin address. Bitcoin addresses start with '1', '3', or 'bc1'.",
            )
    elif "SOLANA" in net or net == "SOL":
        if not is_sol:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not a Solana address. Solana addresses are 32–44 Base58 characters.",
            )
    elif "LITECOIN" in net or net == "LTC":
        if not is_ltc:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not a Litecoin address. LTC addresses start with 'L', 'M', '3', or 'ltc1'.",
            )
    elif "RIPPLE" in net or net == "XRP":
        if not is_xrp:
            raise HTTPException(
                status_code=400,
                detail=f"{wrong_network_hint()}, not an XRP address. XRP addresses start with 'r' and are 25–35 characters long.",
            )


async def get_user_confirmed_deposit_total(user_id: str, db: AsyncSession) -> float:
    """Return total USD value of confirmed deposits from the deposits table."""
    stmt = select(
        func.coalesce(func.sum(func.coalesce(Deposit.fiat_amount, Deposit.amount)), 0.0)
    ).where(
        Deposit.user_id == user_id,
        Deposit.status == DepositStatus.CONFIRMED,
    )
    result = await db.execute(stmt)
    return float(result.scalar() or 0.0)


@router.get("/eligibility")
async def get_withdrawal_eligibility(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Check whether the user has reached the minimum confirmed deposit threshold ($100) to withdraw."""
    total_deposited = await get_user_confirmed_deposit_total(current_user.id, db)
    remaining = max(0.0, MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL - total_deposited)
    return {
        "eligible": total_deposited >= MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL,
        "total_deposited": round(total_deposited, 2),
        "required_deposit": MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL,
        "remaining_deposit": round(remaining, 2),
    }

class WithdrawalRequest(BaseModel):
    asset_symbol: str
    amount: float
    destination_address: str
    blockchain_network: Optional[str] = "ERC20"
    two_fa_code: str

class WithdrawalResponse(BaseModel):
    id: str
    asset_symbol: str
    amount: float
    fee: float
    net_amount: float
    status: str
    created_at: datetime

@router.post("/request", response_model=WithdrawalResponse)
@limiter.limit("2/minute")
async def request_withdrawal(
    request: Request,
    withdrawal_data: WithdrawalRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Request a withdrawal of assets."""
    
    if not current_user.two_factor_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="2FA is not enabled for this account. Please enable 2FA to perform withdrawals."
        )
        
    if not withdrawal_data.two_fa_code:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="2FA code is required for withdrawals."
        )

    from app.utils.auth import verify_totp
    if not verify_totp(current_user.two_factor_secret, withdrawal_data.two_fa_code):
        raise HTTPException(status_code=401, detail="Invalid 2FA code")

    total_deposited = await get_user_confirmed_deposit_total(current_user.id, db)
    if total_deposited < MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"You must deposit at least ${MIN_TOTAL_DEPOSIT_FOR_WITHDRAWAL:.2f} in total before you can withdraw. "
                f"Current confirmed deposits: ${total_deposited:.2f}."
            ),
        )
            
    validate_wallet_address(withdrawal_data.blockchain_network, withdrawal_data.destination_address)

    asset_upper = withdrawal_data.asset_symbol.upper().strip()
    if asset_upper in ("USD", "USDT", "USDC", "DAI", "BUSD"):
        usd_rate = 1.0
    else:
        from app.utils.market import get_live_price
        try:
            usd_rate = await get_live_price(asset_upper)
        except Exception as e:
            logger.warning(f"Live price lookup failed for withdrawal {asset_upper}: {e}")
            usd_rate = FALLBACK_USD_PRICES.get(asset_upper, 0.0)
        if not usd_rate or usd_rate <= 0:
            raise HTTPException(status_code=400, detail=f"Unable to price {asset_upper} for withdrawal right now.")
    usd_value = withdrawal_data.amount * usd_rate

    if current_user.trading_balance < usd_value:
         raise HTTPException(status_code=400, detail="Insufficient trading balance")

    withdrawal_id = str(uuid.uuid4())
    fee = withdrawal_data.amount * 0.001 
    net_amount = withdrawal_data.amount - fee
    
    confirmation_token = str(uuid.uuid4())
    confirmation_expires_at = datetime.utcnow() + timedelta(hours=1)
    
    new_withdrawal = Withdrawal(
        id=withdrawal_id,
        user_id=current_user.id,
        asset_symbol=withdrawal_data.asset_symbol.upper(),
        amount=withdrawal_data.amount,
        fee=fee,
        net_amount=net_amount,
        destination_address=withdrawal_data.destination_address,
        blockchain_network=withdrawal_data.blockchain_network,
        status=WithdrawalStatus.AWAITING_CONFIRMATION,
        confirmation_token=confirmation_token,
        confirmation_expires_at=confirmation_expires_at,
    )
    
    current_user.trading_balance -= usd_value
    current_user.account_balance -= usd_value
    
    txn = Transaction(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        type=TransactionType.WITHDRAWAL,
        asset_symbol=withdrawal_data.asset_symbol.upper(),
        amount=-withdrawal_data.amount,
        usd_amount=-usd_value,
        description=f"Withdrawal {withdrawal_data.asset_symbol.upper()} ({withdrawal_data.blockchain_network or 'On-chain'})",
        reference_id=withdrawal_id,
        status="PENDING",
    )
    
    db.add(new_withdrawal)
    db.add(txn)
    await db.commit()

    try:
        email_sent = await EmailService.send_withdrawal_confirmation(
            email=current_user.email,
            amount=str(withdrawal_data.amount),
            currency=withdrawal_data.asset_symbol.upper(),
            token=confirmation_token,
        )
        if not email_sent:
            raise RuntimeError("Email delivery returned False")
    except Exception as e:
        logger.error(f"Failed to send withdrawal confirmation email for {withdrawal_id}: {str(e)}")
        new_withdrawal.status = WithdrawalStatus.CANCELLED
        new_withdrawal.confirmation_token = None 
        txn.status = "FAILED"
        current_user.trading_balance += usd_value
        current_user.account_balance += usd_value
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send confirmation email. Withdrawal has been cancelled and funds restored."
        )
    
    return WithdrawalResponse(
        id=withdrawal_id,
        asset_symbol=withdrawal_data.asset_symbol.upper(),
        amount=withdrawal_data.amount,
        fee=fee,
        net_amount=net_amount,
        status=WithdrawalStatus.AWAITING_CONFIRMATION.value,
        created_at=datetime.utcnow()
    )

@router.get("/history", response_model=List[WithdrawalResponse])
@limiter.limit("10/minute")
async def get_withdrawal_history(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Get user's withdrawal history."""
    stmt = select(Withdrawal).where(Withdrawal.user_id == current_user.id).order_by(Withdrawal.created_at.desc())
    result = await db.execute(stmt)
    withdrawals = result.scalars().all()
    
    return [
        WithdrawalResponse(
            id=w.id,
            asset_symbol=w.asset_symbol,
            amount=w.amount,
            fee=w.fee,
            net_amount=w.net_amount,
            status=w.status.value,
            created_at=w.created_at
        ) for w in withdrawals
    ]

@router.post("/{withdrawal_id}/cancel")
@limiter.limit("5/minute")
async def cancel_withdrawal(
    request: Request,
    withdrawal_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Cancel a pending withdrawal request."""
    stmt = select(Withdrawal).where(
        Withdrawal.id == withdrawal_id, 
        Withdrawal.user_id == current_user.id
    ).with_for_update()
    
    result = await db.execute(stmt)
    withdrawal = result.scalar_one_or_none()
    
    if not withdrawal:
        raise HTTPException(status_code=404, detail="Withdrawal not found")
    
    if withdrawal.status not in [WithdrawalStatus.PENDING_2FA, WithdrawalStatus.AWAITING_CONFIRMATION, WithdrawalStatus.PENDING_APPROVAL]:
        raise HTTPException(status_code=400, detail="Only pending withdrawals can be cancelled")
        
    withdrawal.status = WithdrawalStatus.CANCELLED
    
    tx_stmt = select(Transaction).where(Transaction.reference_id == withdrawal.id)
    tx_result = await db.execute(tx_stmt)
    orig_tx = tx_result.scalar_one_or_none()
    if orig_tx and orig_tx.usd_amount is not None:
        usd_value = abs(float(orig_tx.usd_amount))
    else:
        usd_rate = 50000.0 if withdrawal.asset_symbol == "BTC" else 1.0
        usd_value = withdrawal.amount * usd_rate
    if orig_tx:
        orig_tx.status = "CANCELLED"
    current_user.trading_balance += usd_value
    current_user.account_balance += usd_value
    
    await db.commit()
    return {"message": "Withdrawal cancelled and balance refunded"}


@router.get("/confirm")
@router.post("/confirm")
@limiter.limit("5/minute")
async def confirm_withdrawal(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Confirm a pending withdrawal using an email confirmation token."""
    if not token:
        raise HTTPException(status_code=400, detail="Token is required")

    stmt = select(Withdrawal).where(
        Withdrawal.confirmation_token == token
    ).with_for_update()
    
    result = await db.execute(stmt)
    withdrawal = result.scalar_one_or_none()

    if not withdrawal:
        raise HTTPException(status_code=404, detail="Withdrawal confirmation not found")

    if withdrawal.status != WithdrawalStatus.AWAITING_CONFIRMATION:
        raise HTTPException(status_code=400, detail="Withdrawal is not awaiting confirmation")

    if withdrawal.confirmation_expires_at and withdrawal.confirmation_expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Withdrawal confirmation token has expired")

    withdrawal.status = WithdrawalStatus.PENDING_APPROVAL
    withdrawal.approved_at = datetime.utcnow()
    await db.commit()

    return {"message": "Withdrawal confirmed and moved to pending approval"}
