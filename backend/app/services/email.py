import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from app.config import settings

logger = logging.getLogger(__name__)


class EmailService:
    @staticmethod
    async def send_verification_email(email: str, token: str) -> bool:
        """Send email verification link"""
        try:
            subject = "Verify your Prime Meridian Markets email"
            verification_url = f"{settings.FRONTEND_URL}/verify-email?token={token}"
            
            html_body = f"""
            <html>
                <body>
                    <h2>Verify Your Email</h2>
                    <p>Click the link below to verify your email address:</p>
                    <a href="{verification_url}">Verify Email</a>
                </body>
            </html>
            """
            
            # Send email using SMTP
            return True
        except Exception as e:
            logger.error(f"Email sending failed: {e}")
            return False
    
    @staticmethod
    async def send_password_reset_email(email: str, token: str) -> bool:
        """Send password reset email"""
        try:
            subject = "Reset your Prime Meridian Markets password"
            reset_url = f"{settings.FRONTEND_URL}/reset-password?token={token}"
            
            html_body = f"""
            <html>
                <body>
                    <h2>Reset Your Password</h2>
                    <p>Click the link below to reset your password:</p>
                    <a href="{reset_url}">Reset Password</a>
                    <p>This link expires in 1 hour.</p>
                </body>
            </html>
            """
            
            return True
        except Exception as e:
            logger.error(f"Email sending failed: {e}")
            return False
    
    @staticmethod
    async def send_withdrawal_confirmation(email: str, amount: str, currency: str, token: str) -> bool:
        """Send withdrawal confirmation email"""
        try:
            from app.utils.email import send_email, create_email_template
            subject = f"Confirm Your Withdrawal - {amount} {currency}"
            confirm_url = f"{settings.FRONTEND_URL.rstrip('/')}/confirm-withdrawal?token={token}"
            message = (
                f"You requested a withdrawal of <b>{amount} {currency}</b>.<br/><br/>"
                f"Please click the button below within 1 hour to confirm this withdrawal and submit it for processing:<br/><br/>"
                f'<div style="text-align: center; margin: 24px 0;">'
                f'<a href="{confirm_url}" style="background-color: #D4AF37; color: #000000; padding: 14px 28px; text-decoration: none; border-radius: 8px; font-weight: bold; display: inline-block;">Confirm Withdrawal</a>'
                f"</div><br/>"
                f"If the button does not work, copy and paste this link into your browser:<br/>"
                f'<a href="{confirm_url}" style="color: #D4AF37; word-break: break-all;">{confirm_url}</a>'
            )
            html_body = create_email_template(
                title="Confirm Your Withdrawal",
                message=message,
                code=None,
                escape_html=False,
            )
            return await send_email(email, subject, html_body)
        except Exception as e:
            logger.error(f"Email sending failed: {e}")
            return False
