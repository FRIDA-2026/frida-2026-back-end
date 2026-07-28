import logging
import uuid
from pathlib import Path

import anyio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings
from app.core.encryption import CHUNK_SIZE, encrypt_chunk
from app.core.exceptions import DatasetFileTypeException, InternalServerException

logger = logging.getLogger(__name__)


def validate_csv_file(file) -> None:
    filename = getattr(file, "filename", None) or ""
    if not filename.lower().endswith(".csv"):
        raise DatasetFileTypeException("Only CSV files are allowed.")


async def save_encrypted_temp_file(file, key: bytes) -> tuple[str, float]:
    temp_path = settings.TEMP_DIR / f"{uuid.uuid4()}_{file.filename}.enc"
    temp_path.parent.mkdir(parents=True, exist_ok=True)

    aesgcm = AESGCM(key)
    file_size_bytes = 0

    try:
        async with await anyio.open_file(str(temp_path), "wb") as enc_file:
            seq = 0
            while True:
                chunk = await file.read(CHUNK_SIZE)
                if not chunk:
                    break
                file_size_bytes += len(chunk)
                if file_size_bytes > settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024:
                    raise DatasetFileTypeException(f"File exceeds maximum size of {settings.MAX_UPLOAD_SIZE_MB}MB.")
                await enc_file.write(encrypt_chunk(aesgcm, chunk, seq, is_last=False))
                seq += 1
            await enc_file.write(encrypt_chunk(aesgcm, b"", seq, is_last=True))
    except DatasetFileTypeException:
        await remove_file(str(temp_path))
        raise
    except Exception as e:
        await remove_file(str(temp_path))
        logger.error(f"Failed to save encrypted temp file: {e}")
        raise InternalServerException("Could not save the uploaded file.") from e

    return str(temp_path), file_size_bytes / (1024 * 1024)


async def remove_file(path: str) -> None:
    if not path:
        return

    def sync_remove():
        p = Path(path)
        if p.exists():
            p.unlink()

    await anyio.to_thread.run_sync(sync_remove)
