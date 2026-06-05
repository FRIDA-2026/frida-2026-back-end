import logging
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

redis_client = RedisClient()