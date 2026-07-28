import hashlib
import logging
import secrets
from datetime import UTC, datetime

from app.core.exceptions import (
    AuthenticationException,
    ConflictException,
    EntityNotFoundException,
    PermissionDeniedException,
    ValidationException,
)
from app.models.peer import Peer, PeerStatus
from app.models.user import User, UserRole
from app.repositories.peer import PeerRepository
from app.repositories.user import UserRepository
from app.schemas.peer import PeerActivationResponse, PeerAdminResponse

logger = logging.getLogger(__name__)


class PeerService:
    def __init__(self, peer_repository: PeerRepository, user_repository: UserRepository):
        self.peer_repository = peer_repository
        self.user_repository = user_repository

    async def create_pending(
        self,
        user_id: int,
        name: str,
        region: str | None,
        tier: str | None,
        admin_user: User,
    ) -> PeerAdminResponse:
        if admin_user.role != UserRole.ADMIN:
            raise PermissionDeniedException("Only admins can create peer records")

        user = await self.user_repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.role != UserRole.CLIENT:
            raise ValidationException("Peer must be linked to a CLIENT user")

        peer = Peer(
            user_id=user_id,
            name=name,
            region=region,
            tier=tier,
            status=PeerStatus.PENDING,
        )
        await self.peer_repository.create(peer)
        await self.peer_repository.db.commit()
        await self.peer_repository.db.refresh(peer)

        return PeerAdminResponse.model_validate(peer)

    async def activate(self, peer_id: int, current_user: User) -> PeerActivationResponse:
        peer = await self.peer_repository.get_by_id(peer_id)
        if not peer:
            raise EntityNotFoundException("Peer")

        if peer.user_id != current_user.id:
            raise PermissionDeniedException("Cannot activate a peer owned by another user")

        if peer.status == PeerStatus.ACTIVE:
            raise ConflictException("Peer is already active")

        if peer.status == PeerStatus.SUSPENDED:
            raise ConflictException("Peer is suspended")

        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode()).hexdigest()

        peer.api_token_hash = token_hash
        peer.status = PeerStatus.ACTIVE
        await self.peer_repository.db.commit()
        await self.peer_repository.db.refresh(peer)

        return PeerActivationResponse(
            id=peer.id,
            name=peer.name,
            api_token=token,
            status=peer.status.value,
        )

    async def authenticate_peer(self, token: str) -> Peer:
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        peer = await self.peer_repository.get_by_token_hash(token_hash)

        if not peer:
            raise AuthenticationException("Invalid peer token")

        if peer.status == PeerStatus.SUSPENDED:
            raise AuthenticationException("Peer is suspended")

        return peer

    async def record_poll(self, peer_id: int, version: str | None) -> Peer:
        peer = await self.peer_repository.get_by_id(peer_id)
        if not peer:
            raise EntityNotFoundException("Peer")

        peer.last_poll_at = datetime.now(UTC)
        peer.version = version

        if peer.status == PeerStatus.PENDING:
            peer.status = PeerStatus.ACTIVE

        await self.peer_repository.db.commit()
        await self.peer_repository.db.refresh(peer)

        return peer
