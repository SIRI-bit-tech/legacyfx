from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta, timezone
import uuid
import logging

logger = logging.getLogger(__name__)
from app.database import get_db, get_read_db
from app.models.user import User, UserStatus
from app.schemas.auth import (
    RegisterRequest, RegisterResponse, LoginRequest, 
    TokenResponse, PasswordResetRequest, VerifyEmailRequest,
    ChangePasswordRequest
)
from app.utils.auth import (
    hash_password, verify_password, create_access_token, 
    create_refresh_token, verify_token, generate_otp, 
    get_current_user, oauth2_scheme
)
from app.utils.email import send_email, create_email_template
from app.config import get_settings
from app.core.rate_limit import limiter

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
settings = get_settings()

@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("5/minute")
async def register(
    request: Request,
    register_data: RegisterRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    # Normalize email to lowercase
    clean_email = (register_data.email or '').strip().lower()

    # Check if email already registered
    stmt_email = select(User).where(func.lower(User.email) == clean_email)
    result_email = await db.execute(stmt_email)
    if result_email.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists. Please log in or use a different email."
        )

    # Determine username
    username = register_data.username or register_data.email.split('@')[0]
    
    # Check if username already taken
    if username:
        stmt_username = select(User).where(User.username == username)
        result_username = await db.execute(stmt_username)
        if result_username.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This username is already taken. Please choose a different username."
            )
    
    # Generate verification code and referral code for new user
    verification_code = generate_otp()
    from app.services.referral_service import ReferralService
    new_referral_code = await ReferralService.generate_referral_code(username, db)
    
    # Create new user
    user_id = str(uuid.uuid4())
    new_user = User(
        id=user_id,
        email=clean_email,
        username=username,
        password_hash=hash_password(register_data.password),
        first_name=register_data.first_name,
        last_name=register_data.last_name,
        phone=register_data.phone,
        date_of_birth=register_data.date_of_birth,
        account_type=register_data.account_type,
        status=UserStatus.PENDING_VERIFICATION,
        email_verified=False,
        email_verification_token=verification_code,
        email_verification_expires_at=datetime.utcnow() + timedelta(minutes=15),
        referral_code=new_referral_code
    )
    
    try:
        db.add(new_user)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email or username already exists."
        )
    
    # Process referral signup if referral code provided
    if register_data.referral_code:
        try:
            from app.utils.ably import get_ably_client
            ably_client = get_ably_client()
            await ReferralService.process_referral_signup(
                referred_user_id=user_id,
                referral_code=register_data.referral_code,
                db=db,
                ably_client=ably_client
            )
            await db.commit()
        except Exception as e:
            logger.error(f"Failed to process referral signup: {e}")
    
    # Send verification email in background
    email_content = create_email_template(
        title="Email Verification",
        code=verification_code,
        message="Welcome to Prime Meridian Markets! Please use the code above to verify your email address and activate your account.",
        validity_minutes=15
    )
    
    background_tasks.add_task(
        send_email,
        register_data.email,
        "Verify Your Prime Meridian Markets Account",
        email_content
    )
    
    return RegisterResponse(
        message="Registration successful. Please check your email for the verification code.",
        user_id=user_id,
        require_verification=True
    )

@router.post("/verify-email")
@limiter.limit("10/minute")
async def verify_email(
    request: Request,
    verify_data: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(User).where(User.email == verify_data.email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    generic_error = "Invalid or expired verification code"
    
    if (
        not user or 
        user.email_verification_token != verify_data.code or 
        not user.email_verification_expires_at or 
        user.email_verification_expires_at < datetime.utcnow()
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=generic_error)
        
    user.email_verified = True
    user.status = UserStatus.PENDING_VERIFICATION
    user.email_verification_token = None
    user.email_verification_expires_at = None
    
    await db.commit()
    
    return {
        "message": "Email verified successfully. Account registration is undergoing compliance review.",
        "user_id": user.id,
        "requires_approval": True
    }

@router.post("/login", response_model=TokenResponse)
@limiter.limit("5/minute")
async def login(
    request: Request,
    response: Response,
    login_data: LoginRequest,
    db: AsyncSession = Depends(get_db)
):
    clean_email = (login_data.email or '').strip().lower()
    stmt = select(User).where(func.lower(User.email) == clean_email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if user and user.locked_until and user.locked_until > datetime.utcnow():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is temporarily locked due to too many failed login attempts. Please try again later."
        )

    if not user or not verify_password(login_data.password, user.password_hash):
        if user:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= 5:
                user.locked_until = datetime.utcnow() + timedelta(minutes=15)
            await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password"
        )
    
    user_status_str = user.status.value if hasattr(user.status, 'value') else str(user.status)
    if user_status_str == "PENDING_VERIFICATION":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is undergoing account verification (takes 24-48 hours). You will receive an email once approved."
        )
    
    if user_status_str == "SUSPENDED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is suspended. Please contact support."
        )

    if user_status_str != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is not active. Please contact support."
        )
    
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login = datetime.utcnow()
    await record_login(user.id, request, db)
    await db.commit()
    
    access_token = create_access_token(data={"sub": user.id})
    refresh_token = create_refresh_token(data={"sub": user.id})
    
    is_production = settings.ENVIRONMENT == "production"
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=is_production,
        samesite="lax",
        max_age=7 * 24 * 60 * 60
    )
    
    return TokenResponse(
        access_token=access_token,
        user_id=user.id,
        expires_in=15 * 60
    )

@router.post("/refresh", response_model=TokenResponse)
async def refresh_token_endpoint(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db)
):
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")
        
    payload = verify_token(refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid refresh token")
        
    jti = payload.get("jti")
    user_id = payload.get("sub")
    
    from app.models.security import TokenBlocklist
    stmt = select(TokenBlocklist).where(TokenBlocklist.jti == jti)
    result = await db.execute(stmt)
    if result.scalar_one_or_none():
        raise HTTPException(status_code=401, detail="Refresh token revoked")
        
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if not user or user.status == "SUSPENDED":
        raise HTTPException(status_code=401, detail="User inactive or suspended")
        
    db.add(TokenBlocklist(id=str(uuid.uuid4()), jti=jti))
    
    new_access_token = create_access_token(data={"sub": user.id})
    new_refresh_token = create_refresh_token(data={"sub": user.id})
    
    await db.commit()
    
    is_production = settings.ENVIRONMENT == "production"
    response.set_cookie(
        key="refresh_token",
        value=new_refresh_token,
        httponly=True,
        secure=is_production,
        samesite="lax",
        max_age=7 * 24 * 60 * 60
    )
    
    return TokenResponse(
        access_token=new_access_token,
        user_id=user.id,
        expires_in=15 * 60
    )

@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
):
    payload = verify_token(token)
    if payload and payload.get("jti"):
        from app.models.security import TokenBlocklist
        
        jti = payload.get("jti")
        stmt = select(TokenBlocklist).where(TokenBlocklist.jti == jti)
        result = await db.execute(stmt)
        if not result.scalar_one_or_none():
            blocklist_entry = TokenBlocklist(
                id=str(uuid.uuid4()),
                jti=jti
            )
            db.add(blocklist_entry)
            
    # Also blocklist refresh token from cookie if exists
    refresh_token = request.cookies.get("refresh_token")
    if refresh_token:
        refresh_payload = verify_token(refresh_token)
        if refresh_payload and refresh_payload.get("jti"):
            refresh_jti = refresh_payload.get("jti")
            from app.models.security import TokenBlocklist
            stmt = select(TokenBlocklist).where(TokenBlocklist.jti == refresh_jti)
            result = await db.execute(stmt)
            if not result.scalar_one_or_none():
                db.add(TokenBlocklist(id=str(uuid.uuid4()), jti=refresh_jti))
                
    await db.commit()
    
    # Delete the cookie
    is_production = settings.ENVIRONMENT == "production"
    response.delete_cookie(
        key="refresh_token",
        httponly=True,
        secure=is_production,
        samesite="lax"
    )
            
    return {"message": "Logged out successfully"}

@router.get("/session")
async def get_session(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_read_db)
):
    stmt = select(User).where(User.id == current_user.id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return {
        "user_id": user.id,
        "email": user.email,
        "username": user.username,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone": user.phone,
        "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
        "account_type": user.account_type,
        "profile_picture_url": user.profile_picture_url,
        "tier": user.tier,
        "email_verified": user.email_verified,
        "two_fa_enabled": user.two_factor_enabled,
        "status": user.status,
        "kyc_status": user.kyc_status,
        "last_login": user.last_login,
        "account_balance": user.account_balance,
        "created_at": user.created_at,
        # Trading Preferences
        "default_order_type": user.default_order_type,
        "default_lot_size": user.default_lot_size,
        "default_leverage": user.default_leverage,
        "confirmation_dialogs": user.confirmation_dialogs,
        "one_click_trading": user.one_click_trading,
        "slippage_tolerance": user.slippage_tolerance,
        # Legal & Compliance
        "tax_residency": user.tax_residency,
        "data_sharing_enabled": user.data_sharing_enabled,
        # Referral
        "referral_code": user.referral_code,
    }

@router.post("/resend-verification-email")
@limiter.limit("3/minute")
async def resend_verification_email(
    request: Request,
    resend_data: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    stmt = select(User).where(User.email == resend_data.email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if not user or user.email_verified:
        return {"message": "If an account exists with this email, a verification code has been sent"}
    
    verification_code = generate_otp()
    user.email_verification_token = verification_code
    await db.commit()
    
    email_content = create_email_template(
        title="Email Verification",
        code=verification_code,
        message="A new verification code has been requested for your Prime Meridian Markets account. Please use the code above to verify your email.",
        validity_minutes=15
    )
    background_tasks.add_task(
        send_email, 
        resend_data.email, 
        "Verify your Prime Meridian Markets account", 
        email_content
    )
    
    return {"message": "Verification code has been sent to your email"}

@router.post("/forgot-password")
@limiter.limit("3/minute")
async def forgot_password(
    request: Request,
    reset_data: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    clean_email = (reset_data.email or '').strip().lower()
    stmt = select(User).where(func.lower(User.email) == clean_email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if user:
        import secrets
        import hashlib
        
        raw_token = secrets.token_urlsafe(32)
        hashed_token = hashlib.sha256(raw_token.encode()).hexdigest()
        
        user.password_reset_token = hashed_token
        user.password_reset_expires_at = datetime.utcnow() + timedelta(minutes=60)
        await db.commit()
        
        frontend_url = getattr(settings, "FRONTEND_URL", "http://localhost:3000")
        reset_link = f"{frontend_url}/reset-password?token={raw_token}"
        email_content = create_email_template(
            title="Password Reset Request",
            code="",
            message=f"You requested a password reset. Please click the button below to set a new password. This link will expire in 60 minutes.<br/><br/><a href='{reset_link}' style='display:inline-block;padding:12px 24px;background:#D3A376;color:#fff;text-decoration:none;border-radius:6px;font-weight:bold;'>Reset Password</a>",
            validity_minutes=60,
            escape_html=False
        )
        
        background_tasks.add_task(
            send_email,
            user.email,
            "Reset your Prime Meridian Markets password",
            email_content
        )
        
    return {"message": "If an account exists with this email, a reset link has been sent"}

from app.schemas.auth import PasswordResetConfirm
@router.post("/reset-password")
@limiter.limit("3/minute")
async def reset_password(
    request: Request,
    reset_data: PasswordResetConfirm,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    import hashlib
    hashed_token = hashlib.sha256(reset_data.token.encode()).hexdigest()
    stmt = select(User).where(User.password_reset_token == hashed_token)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    
    if not user or not user.password_reset_expires_at or user.password_reset_expires_at < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
        
    user.password_hash = hash_password(reset_data.new_password)
    user.password_reset_token = None
    user.password_reset_expires_at = None
    
    # Unlock account if it was locked
    user.failed_login_attempts = 0
    user.locked_until = None
    
    await db.commit()
    
    email_content = create_email_template(
        title="Password Changed",
        code="",
        message="Your Prime Meridian Markets password has been successfully changed. If you did not make this change, please contact support immediately.",
        validity_minutes=0
    )
    background_tasks.add_task(
        send_email,
        user.email,
        "Your Prime Meridian Markets password was changed",
        email_content
    )
    
    return {"message": "Password has been successfully reset"}

@router.post("/change-password")
async def change_password(
    request: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    if not verify_password(request.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Invalid current password")
    
    current_user.password_hash = hash_password(request.new_password)
    await db.commit()
    return {"message": "Password updated successfully"}

@router.get("/2fa/setup")
async def setup_2fa(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    import pyotp
    import qrcode
    import io
    import base64
    import json

    secret = pyotp.random_base32()
    user_email = current_user.email
    otp_uri = pyotp.totp.TOTP(secret).provisioning_uri(
        name=user_email,
        issuer_name="Prime Meridian Markets"
    )

    img = qrcode.make(otp_uri)
    buffered = io.BytesIO()
    img.save(buffered, format="PNG")
    img_str = base64.b64encode(buffered.getvalue()).decode()

    # Generate backup codes
    backup_codes = [str(uuid.uuid4())[:8] for _ in range(5)]

    current_user.two_factor_secret = secret
    current_user.backup_codes = json.dumps(backup_codes)
    await db.commit()

    return {
        "secret": secret,
        "qr_code": f"data:image/png;base64,{img_str}",
        "backup_codes": backup_codes
    }

@router.post("/2fa/enable")
async def enable_2fa(
    request: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    import pyotp
    code = str(request.get("code") or "").strip().replace(" ", "")
    if not code:
        raise HTTPException(status_code=400, detail="Code is required")

    if not current_user.two_factor_secret:
        raise HTTPException(status_code=400, detail="2FA setup has not been initialized. Please restart 2FA setup.")

    totp = pyotp.TOTP(current_user.two_factor_secret)
    if totp.verify(code, valid_window=1):
        current_user.two_factor_enabled = True
        await db.commit()
        return {"message": "2FA enabled successfully"}
    else:
        raise HTTPException(status_code=400, detail="Invalid verification code")

@router.post("/2fa/disable")
async def disable_2fa(
    request: dict,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # For security, require password to disable 2FA
    password = request.get("password")
    if not password or not verify_password(password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Invalid password")
        
    current_user.two_factor_enabled = False
    current_user.two_factor_secret = None
    current_user.backup_codes = None
    await db.commit()
    return {"message": "2FA disabled successfully"}

@router.get("/login-history")
async def get_login_history(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_read_db)
):
    from app.models.security import LoginHistory
    stmt = select(LoginHistory).where(LoginHistory.user_id == current_user.id).order_by(LoginHistory.login_timestamp.desc()).limit(10)
    result = await db.execute(stmt)
    history = result.scalars().all()
    return history

@router.get("/trusted-devices")
async def get_trusted_devices(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_read_db)
):
    from app.models.security import TrustedDevice
    stmt = select(TrustedDevice).where(TrustedDevice.user_id == current_user.id, TrustedDevice.is_trusted == True)
    result = await db.execute(stmt)
    devices = result.scalars().all()
    return devices

@router.delete("/trusted-devices/{device_id}")
async def remove_trusted_device(
    device_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    from app.models.security import TrustedDevice
    stmt = select(TrustedDevice).where(TrustedDevice.id == device_id, TrustedDevice.user_id == current_user.id)
    result = await db.execute(stmt)
    device = result.scalar_one_or_none()
    
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
        
    device.is_trusted = False
    await db.commit()
    return {"message": "Device removed successfully"}

async def record_login(user_id: str, request: Request, db: AsyncSession):
    from app.models.security import LoginHistory
    import uuid
    
    client_host = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")
    
    login_entry = LoginHistory(
        id=str(uuid.uuid4()),
        user_id=user_id,
        ip_address=client_host,
        user_agent=user_agent,
        login_timestamp=datetime.utcnow()
    )
    db.add(login_entry)
    await db.commit()

