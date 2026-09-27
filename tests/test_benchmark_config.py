import pytest
from pydantic import ValidationError

from app.core.config import Settings


def make_settings(**overrides):
    values = {
        "ACCESS_TOKEN_SECRET_KEY": "access",
        "REFRESH_TOKEN_SECRET_KEY": "refresh",
        "EMAIL_TOKEN_SECRET_KEY": "email",
        "DB": "frida",
        "DB_USER": "postgres",
        "DB_PASSWORD": "postgres",
        "DB_HOST": "localhost",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_upload_encryption_is_enabled_by_default():
    assert make_settings().upload_encryption_enabled is True


def test_plaintext_upload_is_limited_to_benchmark_mode():
    settings = make_settings(BENCHMARK_MODE=True, BENCHMARK_DISABLE_UPLOAD_ENCRYPTION=True)
    assert settings.upload_encryption_enabled is False

    with pytest.raises(ValidationError, match="BENCHMARK_MODE"):
        make_settings(BENCHMARK_DISABLE_UPLOAD_ENCRYPTION=True)
