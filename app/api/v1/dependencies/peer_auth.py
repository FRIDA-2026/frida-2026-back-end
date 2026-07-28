from typing import Annotated

from fastapi import Depends, Request

from app.core.exceptions import AuthenticationException
from app.models.peer import Peer

from .services import PeerServiceDep


def _extract_peer_token(request: Request) -> str:
    auth = request.headers.get("Authorization", "")
    if not auth.lower().startswith("bearer "):
        raise AuthenticationException("Invalid peer token")
    return auth[7:].strip()


async def get_current_peer(
    token: Annotated[str, Depends(_extract_peer_token)],
    peer_service: PeerServiceDep,
) -> Peer:
    return await peer_service.authenticate_peer(token)


PeerDep = Annotated[Peer, Depends(get_current_peer)]
