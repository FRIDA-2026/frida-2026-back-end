import httpx

class HttpClient:
    client: httpx.AsyncClient = None

    @classmethod
    async def get_client(cls) -> httpx.AsyncClient:
        if cls.client is None or cls.client.is_closed:
            cls.client = httpx.AsyncClient(timeout=10.0)
        return cls.client
    
    @classmethod
    async def close_client(cls):
        if cls.client:
            await cls.client.aclose()
            cls.client = None

http_client = HttpClient()