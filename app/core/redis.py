import logging
from functools import lru_cache

import redis as sync_redis
import redis.asyncio as redis

from app.core.config import settings

logger = logging.getLogger(__name__)

class RedisClient:
    def __init__(self):
        self.client: redis.Redis | None = None

    async def connect(self) -> None:
        if self.client is None:
            self.client = redis.from_url(settings.REDIS_URL, decode_responses=True)
            logger.info("Connected to Redis successfully.")

    async def disconnect(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None
            logger.info("Disconnected from Redis.")

    async def get_client(self) -> redis.Redis:
        if self.client is None:
            await self.connect()
        return self.client
    
    async def is_rate_limited(self, action: str, identifier: str, expires: int = 60) -> bool:
        """
        Checks if a specific action is on cooldown for a given identifier (e.g., email).
        If not, sets the cooldown lock.
        Returns True if the action is currently rate-limited (on cooldown).
        """
        try:
            client = await self.get_client()
            key = f"cooldown:{action}:{identifier}"
            if await client.get(key):
                return True
            await client.setex(key, expires, "1") 
            return False
        except Exception as e:
            logger.error(
                f"Redis error during rate limiting for action '{action}'. Failing open.", 
                exc_info=True
            )
            return False

redis_client = RedisClient()


@lru_cache(maxsize=1)
def get_sync_redis() -> sync_redis.Redis:
    """Process-wide synchronous Redis client for Celery workers.

    Cached so each task reuses one connection pool instead of opening (and
    leaking) a new one. Unlike the async ``RedisClient``, this is created
    *without* ``decode_responses`` because workers read raw binary values (e.g.
    AES encryption keys) that must come back as ``bytes``, not decoded ``str``.
    """
    return sync_redis.from_url(settings.REDIS_URL)