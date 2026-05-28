import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.services.email import EmailService

# Tests call EmailService.send_activation_email directly because email sending
# happens in a BackgroundTask and depends on external SMTP configuration.

@pytest.mark.asyncio
async def test_send_activation_email_not_configured():
    with patch("app.services.email.settings") as mock_settings:
        mock_settings.MAIL_SERVER = None
        mock_settings.MAIL_USERNAME = None
        mock_settings.MAIL_PASSWORD = None
        mock_settings.MAIL_FROM = None

        result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")

    assert result is False


@pytest.mark.asyncio
async def test_send_activation_email_success():
    with patch("app.services.email.settings") as mock_settings:
        mock_settings.MAIL_SERVER = "smtp.test.com"
        mock_settings.MAIL_USERNAME = "user"
        mock_settings.MAIL_PASSWORD = "pass"
        mock_settings.MAIL_FROM = "from@test.com"
        mock_settings.MAIL_PORT = 587
        mock_settings.MAIL_FROM_NAME = "Test"
        mock_settings.MAIL_STARTTLS = True
        mock_settings.MAIL_SSL_TLS = False
        mock_settings.USE_CREDENTIALS = True
        mock_settings.VALIDATE_CERTS = True
        mock_settings.FRONTEND_URL = "http://localhost:3000"

        with patch("app.services.email.FastMail") as mock_fastmail:
            mock_fm_instance = MagicMock()
            mock_fm_instance.send_message = AsyncMock(return_value=None)
            mock_fastmail.return_value = mock_fm_instance

            result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")

    assert result is True
    mock_fm_instance.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_send_activation_email_smtp_failure():
    with patch("app.services.email.settings") as mock_settings:
        mock_settings.MAIL_SERVER = "smtp.test.com"
        mock_settings.MAIL_USERNAME = "user"
        mock_settings.MAIL_PASSWORD = "pass"
        mock_settings.MAIL_FROM = "from@test.com"
        mock_settings.MAIL_PORT = 587
        mock_settings.MAIL_FROM_NAME = "Test"
        mock_settings.MAIL_STARTTLS = True
        mock_settings.MAIL_SSL_TLS = False
        mock_settings.USE_CREDENTIALS = True
        mock_settings.VALIDATE_CERTS = True
        mock_settings.FRONTEND_URL = "http://localhost:3000"

        with patch("app.services.email.FastMail") as mock_fastmail:
            mock_fm_instance = MagicMock()
            mock_fm_instance.send_message = AsyncMock(side_effect=Exception("SMTP error"))
            mock_fastmail.return_value = mock_fm_instance

            result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")

    assert result is False