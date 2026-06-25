from fastapi_mail import FastMail, MessageSchema, ConnectionConfig, MessageType
from app.core.config import settings
from pathlib import Path
import logging

BASE_DIR = Path(__file__).resolve().parent.parent

logger = logging.getLogger(__name__)

class EmailService:
 
    @staticmethod
    def _is_configured() -> bool:
        return all([
            settings.MAIL_SERVER,
            settings.MAIL_USERNAME,
            settings.MAIL_PASSWORD,
            settings.MAIL_FROM,
        ])
 
    @staticmethod
    def _get_conf() -> ConnectionConfig:
        return ConnectionConfig(
            MAIL_USERNAME=settings.MAIL_USERNAME,
            MAIL_PASSWORD=settings.MAIL_PASSWORD,
            MAIL_FROM=settings.MAIL_FROM,
            MAIL_PORT=settings.MAIL_PORT,
            MAIL_SERVER=settings.MAIL_SERVER,
            MAIL_FROM_NAME=settings.MAIL_FROM_NAME,
            MAIL_STARTTLS=settings.MAIL_STARTTLS,
            MAIL_SSL_TLS=settings.MAIL_SSL_TLS,
            USE_CREDENTIALS=settings.USE_CREDENTIALS,
            VALIDATE_CERTS=settings.VALIDATE_CERTS,
            TEMPLATE_FOLDER=BASE_DIR / 'templates',
        )
 
    @staticmethod
    async def send_activation_email(email_to: str, token: str, first_name: str, last_name: str) -> bool:
        if not EmailService._is_configured():
            logger.warning("Email service not configured. Skipping sending activation email.")
            return False
 
        backend_url = settings.BACKEND_URL.rstrip("/")
        api_v1_prefix = settings.API_V1_STR.strip("/")
        activation_url = f"{backend_url}/{api_v1_prefix}/users/activate?token={token}"
 
        message = MessageSchema(
            subject="Email Verification",
            recipients=[email_to],
            template_body={
                "activation_url": activation_url,
                "email": email_to,
                "name": f"{first_name} {last_name}",
            },
            subtype=MessageType.html,
        )
 
        try:
            fm = FastMail(EmailService._get_conf())
            await fm.send_message(message, template_name="activation.html")
            return True
        except Exception:
            logger.exception("Failed to send activation email", extra={"email": email_to})
            return False
 
    @staticmethod
    async def send_password_reset_email(email_to: str, token: str, first_name: str, last_name: str) -> bool:
        if not EmailService._is_configured():
            logger.warning("Email service not configured. Skipping sending password reset email.")
            return False
 
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        reset_url = f"{frontend_url}/reset-password?token={token}"
 
        message = MessageSchema(
            subject="Password Reset",
            recipients=[email_to],
            template_body={
                "reset_url": reset_url,
                "email": email_to,
                "name": f"{first_name} {last_name}",
            },
            subtype=MessageType.html,
        )
 
        try:
            fm = FastMail(EmailService._get_conf())
            await fm.send_message(message, template_name="password_reset.html")
            return True
        except Exception:
            logger.exception("Failed to send password reset email", extra={"email": email_to})
            return False