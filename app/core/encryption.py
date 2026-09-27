import io
import logging
import os
import struct
from collections.abc import Iterator

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings
from app.core.redis import get_sync_redis, redis_client

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1MB
NONCE_SIZE = 12
KEY_SIZE = 32
ENCRYPTION_KEY_PREFIX = "enc_key:"


def generate_aes_key() -> bytes:
    return os.urandom(KEY_SIZE)


def encrypt_chunk(aesgcm: AESGCM, chunk: bytes, seq: int, is_last: bool) -> bytes:
    """Encrypts a single chunk into a self-describing frame."""
    nonce = os.urandom(NONCE_SIZE)
    aad = struct.pack(">Q?", seq, is_last)
    ciphertext = aesgcm.encrypt(nonce, chunk, aad)
    return struct.pack(">I?", len(ciphertext), is_last) + nonce + ciphertext


def decrypt_stream(input_stream, key: bytes) -> Iterator[bytes]:
    """Yields decrypted plaintext chunks from a .enc file stream."""
    aesgcm = AESGCM(key)
    seq = 0
    seen_final = False
    while True:
        size_bytes = input_stream.read(4)
        if not size_bytes:
            break
        if seen_final:
            raise RuntimeError("Encrypted stream has data after its final chunk.")
        ciphertext_size = struct.unpack(">I", size_bytes)[0]
        is_last = struct.unpack(">?", input_stream.read(1))[0]
        nonce = input_stream.read(NONCE_SIZE)
        ciphertext = input_stream.read(ciphertext_size)
        aad = struct.pack(">Q?", seq, is_last)
        plaintext = aesgcm.decrypt(nonce, ciphertext, aad)
        if plaintext:
            yield plaintext
        seq += 1
        if is_last:
            seen_final = True
    if seq and not seen_final:
        raise RuntimeError("Encrypted stream is truncated: final chunk marker not found.")


class DecryptedReader(io.RawIOBase):
    """Read-only file-like wrapper over a ``decrypt_stream`` generator.

    Lets consumers read decrypted plaintext on demand (e.g. pass it to
    ``polars.read_csv``) without materializing the whole payload in memory.
    """

    def __init__(self, chunks: Iterator[bytes]):
        self._chunks = chunks
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        while not self._buffer:
            try:
                self._buffer = next(self._chunks)
            except StopIteration:
                return 0
        n = min(len(b), len(self._buffer))
        b[:n] = self._buffer[:n]
        self._buffer = self._buffer[n:]
        return n


async def generate_and_store_key(token: str) -> bytes:
    key = generate_aes_key()
    redis = await redis_client.get_client()
    await redis.set(
        f"{ENCRYPTION_KEY_PREFIX}{token}",
        key,
        ex=settings.ENCRYPTION_KEY_TTL_SECONDS,
    )
    return key


async def destroy_key(token: str | None) -> None:
    if not token:
        return
    try:
        redis = await redis_client.get_client()
        await redis.delete(f"{ENCRYPTION_KEY_PREFIX}{token}")
    except Exception as e:
        logger.warning(f"Failed to destroy key {token}: {e}")


def get_key_sync(token: str) -> bytes:
    r = get_sync_redis()
    key = r.get(f"{ENCRYPTION_KEY_PREFIX}{token}")
    if not key:
        raise RuntimeError(f"Encryption key for token {token} not found or expired.")
    return key


def destroy_key_sync(token: str | None) -> None:
    if not token:
        return
    try:
        r = get_sync_redis()
        r.delete(f"{ENCRYPTION_KEY_PREFIX}{token}")
    except Exception as e:
        logger.warning(f"Failed to destroy key {token}: {e}")
