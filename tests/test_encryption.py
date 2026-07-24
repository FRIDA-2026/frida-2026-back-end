import io

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.encryption import DecryptedReader, decrypt_stream, encrypt_chunk, generate_aes_key


def _encrypt_stream(aesgcm, chunks: list[bytes]) -> bytes:
    """Encrypts a sequence of chunks the same way _save_temp_file does:
    sequential chunks followed by an empty is_last sentinel."""
    out = b""
    seq = 0
    for chunk in chunks:
        out += encrypt_chunk(aesgcm, chunk, seq, is_last=False)
        seq += 1
    out += encrypt_chunk(aesgcm, b"", seq, is_last=True)
    return out


def test_decryption_fails_after_key_destruction():
    """Demonstrates crypto-shredding: data becomes unrecoverable once the key is gone."""
    key = generate_aes_key()
    aesgcm = AESGCM(key)

    plaintext = b"name,city\nAlice,SP\nBob,RJ\n"
    encrypted = _encrypt_stream(aesgcm, [plaintext])

    # With key, decrypts successfully (generator yields plaintext chunks)
    buf = io.BytesIO(encrypted)
    decrypted = b"".join(decrypt_stream(buf, key))
    assert decrypted == plaintext

    # DecryptedReader exposes the same plaintext as a file-like object
    buf.seek(0)
    assert DecryptedReader(decrypt_stream(buf, key)).read() == plaintext

    # Destroy the key (simulate destroy_key_sync)
    del key

    # Without the original key, generating a new key won't decrypt.
    # decrypt_stream is lazy, so the InvalidTag only surfaces on consumption.
    wrong_key = generate_aes_key()
    buf2 = io.BytesIO(encrypted)
    with pytest.raises(Exception):  # noqa: B017  # cryptography raises InvalidTag (not imported)
        b"".join(decrypt_stream(buf2, wrong_key))


def test_multi_chunk_roundtrip():
    """Multiple chunks reassemble in order into the original plaintext."""
    key = generate_aes_key()
    aesgcm = AESGCM(key)
    chunks = [b"row-a\n", b"row-b\n", b"row-c\n"]

    encrypted = _encrypt_stream(aesgcm, chunks)
    decrypted = b"".join(decrypt_stream(io.BytesIO(encrypted), key))
    assert decrypted == b"".join(chunks)


def test_truncated_stream_is_rejected():
    """Dropping the final is_last sentinel must be detected as truncation."""
    key = generate_aes_key()
    aesgcm = AESGCM(key)

    truncated = encrypt_chunk(aesgcm, b"row-a\n", 0, is_last=False)
    with pytest.raises(RuntimeError):
        b"".join(decrypt_stream(io.BytesIO(truncated), key))


def test_reordered_chunks_are_rejected():
    """Swapping two chunks breaks the bound sequence -> InvalidTag."""
    key = generate_aes_key()
    aesgcm = AESGCM(key)

    frame0 = encrypt_chunk(aesgcm, b"row-a\n", 0, is_last=False)
    frame1 = encrypt_chunk(aesgcm, b"row-b\n", 1, is_last=False)
    sentinel = encrypt_chunk(aesgcm, b"", 2, is_last=True)

    reordered = frame1 + frame0 + sentinel
    with pytest.raises(Exception):  # noqa: B017  # cryptography raises InvalidTag (not imported)
        b"".join(decrypt_stream(io.BytesIO(reordered), key))
