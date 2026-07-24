import logging
from pathlib import Path

from fastapi_mail import ConnectionConfig, FastMail, MessageSchema, MessageType

from app.core.config import settings

BASE_DIR = Path(__file__).resolve().parent.parent

logger = logging.getLogger(__name__)


class EmailService:
    @staticmethod
    def _is_configured() -> bool:
        return all(
            (
                settings.MAIL_SERVER,
                settings.MAIL_USERNAME,
                settings.MAIL_PASSWORD,
                settings.MAIL_FROM,
            )
        )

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
            TEMPLATE_FOLDER=BASE_DIR / "templates",
        )

    @staticmethod
    async def _send_email(
        email_to: str,
        subject: str,
        template_name: str,
        template_body: dict,
        attachments: list | None = None,
    ) -> bool:

        if not EmailService._is_configured():
            logger.warning(f"Email service not configured. Skipping sending '{subject}' email.")
            return False

        try:
            message = MessageSchema(
                subject=subject,
                recipients=[email_to],
                template_body=template_body,
                subtype=MessageType.html,
                attachments=attachments or [],
            )
            fm = FastMail(EmailService._get_conf())
            await fm.send_message(message, template_name=template_name)
            return True
        except Exception:
            logger.exception(f"Failed to send '{subject}' email", extra={"email": email_to})
            return False

    @staticmethod
    async def send_activation_email(email_to: str, token: str, first_name: str, last_name: str) -> bool:

        frontend_url = settings.FRONTEND_URL.rstrip("/")
        activation_url = f"{frontend_url}/activate?token={token}"

        return await EmailService._send_email(
            email_to=email_to,
            subject="Email Verification",
            template_name="activation.html",
            template_body={
                "activation_url": activation_url,
                "email": email_to,
                "name": f"{first_name} {last_name}",
            },
        )

    @staticmethod
    async def send_certificate_email(
        email_to: str,
        first_name: str,
        last_name: str,
        dataset_name: str,
        pdf_path: str,
        certificate_identifier: str = "",
    ) -> bool:
        """Delivers a finished anonymization certificate to the dataset's owner.

        The PDF is passed by path: fastapi_mail reads it while building the
        message, so the file must still be on disk when this runs.
        """
        return await EmailService._send_email(
            email_to=email_to,
            subject="Your anonymization certificate",
            template_name="certificate_email.html",
            template_body={
                "name": f"{first_name} {last_name}",
                "dataset_name": dataset_name,
                "certificate_identifier": certificate_identifier,
            },
            attachments=[pdf_path],
        )

    @staticmethod
    async def send_deletion_certificate_email(
        email_to: str,
        first_name: str,
        last_name: str,
        dataset_name: str,
        pdf_path: str,
        certificate_identifier: str = "",
    ) -> bool:
        """Tells the owner their dataset was permanently deleted, with the
        certificate attesting it attached.

        The PDF is passed by path: fastapi_mail reads it while building the
        message, so the file must still be on disk when this runs.
        """
        return await EmailService._send_email(
            email_to=email_to,
            subject="Your dataset was deleted",
            template_name="deletion_certificate_email.html",
            template_body={
                "name": f"{first_name} {last_name}",
                "dataset_name": dataset_name,
                "certificate_identifier": certificate_identifier,
            },
            attachments=[pdf_path],
        )

    @staticmethod
    async def send_password_reset_email(email_to: str, token: str, first_name: str, last_name: str) -> bool:
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        reset_url = f"{frontend_url}/recovery/reset-password?token={token}"

        return await EmailService._send_email(
            email_to=email_to,
            subject="Password Reset",
            template_name="password_reset.html",
            template_body={
                "reset_url": reset_url,
                "email": email_to,
                "name": f"{first_name} {last_name}",
            },
        )
