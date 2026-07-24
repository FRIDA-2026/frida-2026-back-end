from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.email import EmailService


@pytest.fixture
def valid_email_settings():
    """Mocka e retorna as configurações de email válidas como padrão para os testes."""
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
        yield mock_settings


@pytest.fixture
def mock_fastmail():
    """Mocka a classe FastMail e retorna a instância simulada para validação de chamadas."""
    with patch("app.services.email.FastMail") as mock_fastmail_class:
        mock_fm_instance = MagicMock()
        mock_fm_instance.send_message = AsyncMock(return_value=None)
        mock_fastmail_class.return_value = mock_fm_instance
        yield mock_fm_instance


@pytest.mark.asyncio
async def test_send_activation_email_not_configured(valid_email_settings):
    valid_email_settings.MAIL_SERVER = None

    result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")
    assert result is False


@pytest.mark.asyncio
async def test_send_activation_email_success(valid_email_settings, mock_fastmail):
    result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")

    assert result is True
    mock_fastmail.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_send_activation_email_smtp_failure(valid_email_settings, mock_fastmail):
    mock_fastmail.send_message.side_effect = Exception("SMTP error")

    result = await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")
    assert result is False


@pytest.mark.asyncio
async def test_send_certificate_email_attaches_the_pdf(valid_email_settings, mock_fastmail, tmp_path):
    """The certificate only reaches the owner if the PDF actually rides along."""
    pdf = tmp_path / "certificate_abc123.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake certificate")

    result = await EmailService.send_certificate_email(
        email_to="dono@example.com",
        first_name="Ana",
        last_name="Silva",
        dataset_name="Censo Demografico 2026",
        pdf_path=str(pdf),
    )

    assert result is True
    mock_fastmail.send_message.assert_called_once()

    message = mock_fastmail.send_message.call_args.args[0]
    upload, _ = message.attachments[0]
    assert upload.filename == "certificate_abc123.pdf"
    assert upload.headers["content-type"] == "application/pdf"


@pytest.mark.asyncio
async def test_send_certificate_email_not_configured(valid_email_settings, tmp_path):
    valid_email_settings.MAIL_SERVER = None
    pdf = tmp_path / "certificate_abc123.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake certificate")

    result = await EmailService.send_certificate_email(
        email_to="dono@example.com",
        first_name="Ana",
        last_name="Silva",
        dataset_name="Censo",
        pdf_path=str(pdf),
    )
    assert result is False


@pytest.mark.asyncio
async def test_send_deletion_certificate_email_attaches_the_pdf(valid_email_settings, mock_fastmail, tmp_path):
    """The owner is told their dataset is gone, with the proof attached."""
    pdf = tmp_path / "deletion_certificate_abc.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake certificate")

    result = await EmailService.send_deletion_certificate_email(
        email_to="dono@example.com",
        first_name="Ana",
        last_name="Silva",
        dataset_name="Censo Demografico 2026",
        pdf_path=str(pdf),
        certificate_identifier="cert-del-1",
    )

    assert result is True
    message = mock_fastmail.send_message.call_args.args[0]
    upload, _ = message.attachments[0]
    assert upload.filename == "deletion_certificate_abc.pdf"
    assert upload.headers["content-type"] == "application/pdf"
    # The wording has to match what happened, not the anonymization flow.
    assert "deletion" in message.subject.lower() or "deleted" in message.subject.lower()


@pytest.mark.asyncio
async def test_attachment_support_leaves_existing_emails_untouched(valid_email_settings, mock_fastmail):
    """Attachments are opt-in: the activation mail must keep going out bare."""
    await EmailService.send_activation_email("test@example.com", "token123", "Test", "User")

    message = mock_fastmail.send_message.call_args.args[0]
    assert message.attachments == []


@pytest.mark.asyncio
async def test_send_password_reset_email_success(valid_email_settings, mock_fastmail):
    result = await EmailService.send_password_reset_email("reset@example.com", "token_reset_123", "John", "Doe")

    assert result is True
    mock_fastmail.send_message.assert_called_once()

    call_args = mock_fastmail.send_message.call_args
    assert call_args[1]["template_name"] == "password_reset.html"


@pytest.mark.asyncio
async def test_send_password_reset_email_not_configured(valid_email_settings):
    valid_email_settings.MAIL_SERVER = None

    result = await EmailService.send_password_reset_email("reset@example.com", "token_reset_123", "John", "Doe")
    assert result is False


@pytest.mark.asyncio
async def test_broken_attachment_returns_false_not_exception(valid_email_settings):
    """A missing or unreadable attachment file must be caught and return False,
    not propagate an unhandled exception."""
    result = await EmailService.send_certificate_email(
        email_to="dono@example.com",
        first_name="Ana",
        last_name="Silva",
        dataset_name="Censo 2026",
        pdf_path="/nonexistent/certificate.pdf",
    )
    assert result is False
