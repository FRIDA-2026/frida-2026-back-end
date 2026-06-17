import pytest
import io
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.encryption import (
    generate_aes_key, encrypt_chunk, decrypt_stream
)


def test_decryption_fails_after_key_destruction():
    """Demonstrates crypto-shredding: data becomes unrecoverable once the key is gone."""
    key = generate_aes_key()
    aesgcm = AESGCM(key)

    plaintext = b"name,city\nAlice,SP\nBob,RJ\n"
    encrypted = encrypt_chunk(aesgcm, plaintext)

    # With key, decrypts successfully
    buf = io.BytesIO(encrypted)
    decrypted = decrypt_stream(buf, key)
    assert decrypted == plaintext

    # Destroy the key (simulate destroy_key_sync)
    del key

    # Without the original key, generating a new key won't decrypt
    wrong_key = generate_aes_key()
    buf2 = io.BytesIO(encrypted)
    with pytest.raises(Exception):  # InvalidTag
        decrypt_stream(buf2, wrong_key)