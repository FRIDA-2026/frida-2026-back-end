from sqlalchemy import select

from app.models.peer import Peer
from app.repositories.base_repository import BaseRepository


class PeerRepository(BaseRepository[Peer]):
    def __init__(self, db):
        super().__init__(db, Peer)
        self.filterable_fields = ["user_id", "status", "region", "tier"]
        self.sortable_fields = ["created_at", "name"]

    async def get_by_token_hash(self, token_hash: str) -> Peer | None:
        result = await self.db.execute(select(Peer).where(Peer.api_token_hash == token_hash))
        return result.scalar_one_or_none()
