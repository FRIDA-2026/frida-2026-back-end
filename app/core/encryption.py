import os
import struct
import redis as sync_redis
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.redis import redis_client
from app.core.config import settings

CHUNK_SIZE = 1024 * 1024  # 1MB
NONCE_SIZE = 12
KEY_SIZE = 32
ENCRYPTION_KEY_PREFIX = "enc_key:"


def generate_aes_key() -> bytes:
    return os.urandom(KEY_SIZE)


def encrypt_chunk(aesgcm: AESGCM, chunk: bytes) -> bytes:
    """Encrypts a single chunk, returns nonce + ciphertext with length prefix."""
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = aesgcm.encrypt(nonce, chunk, None)
    return struct.pack(">I", len(ciphertext)) + nonce + ciphertext


def decrypt_stream(input_stream, key: bytes) -> bytes:
    """Decrypts a full .enc file stream into plaintext bytes."""
    aesgcm = AESGCM(key)
    out = bytearray()
    while True:
        size_bytes = input_stream.read(4)
        if not size_bytes:
            break
        ciphertext_size = struct.unpack(">I", size_bytes)[0]
        nonce = input_stream.read(NONCE_SIZE)
        ciphertext = input_stream.read(ciphertext_size)
        out.extend(aesgcm.decrypt(nonce, ciphertext, None))
    return bytes(out)


async def generate_and_store_key(token: str) -> bytes:
    key = generate_aes_key()
    redis = await redis_client.get_client()
    await redis.set(
        f"{ENCRYPTION_KEY_PREFIX}{token}",
        key,
        ex=settings.ENCRYPTION_KEY_TTL_SECONDS,
    )
    return key


async def destroy_key(token: str) -> None:
    try:
        redis = await redis_client.get_client()
        await redis.delete(f"{ENCRYPTION_KEY_PREFIX}{token}")
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Failed to destroy key {token}: {e}")


def get_key_sync(token: str) -> bytes:
    r = sync_redis.from_url(settings.REDIS_URL)
    key = r.getex(
        f"{ENCRYPTION_KEY_PREFIX}{token}",
        ex=settings.ENCRYPTION_KEY_TTL_SECONDS,
    )
    if not key:
        raise RuntimeError(f"Encryption key for token {token} not found or expired.")
    return key


def destroy_key_sync(token: str) -> None:
    try:
        r = sync_redis.from_url(settings.REDIS_URL)
        r.delete(f"{ENCRYPTION_KEY_PREFIX}{token}")
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Failed to destroy key {token}: {e}")