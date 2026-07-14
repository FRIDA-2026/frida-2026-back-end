import hashlib
from datetime import datetime

def compute_sha256(file_path: str, chunk_size: int = 65536) -> str:
    """Computes SHA-256 hash of a file using buffered/streaming reads."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
        
    sha256_hash = hashlib.sha256()
    with open(file_path, "rb") as f:
        for byte_block in iter(lambda: f.read(chunk_size), b""):
            sha256_hash.update(byte_block)
    return sha256_hash.hexdigest()

def compute_deletion_hash(dataset_id: int, deletion_timestamp: datetime, status: str) -> str:
    """Computes a deterministic hash for deletion records.
    Format: SHA-256(dataset_id + ":" + deletion_timestamp.isoformat() + ":" + status)
    """
    ts_str = deletion_timestamp.isoformat()
    raw_input = f"{dataset_id}:{ts_str}:{status}"
    return hashlib.sha256(raw_input.encode("utf-8")).hexdigest()
