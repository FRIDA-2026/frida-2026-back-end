from fastapi import APIRouter, Header, Response, status

from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.peer_auth import PeerDep
from app.api.v1.dependencies.permissions import AdminRequired
from app.api.v1.dependencies.services import HubJobServiceDep, PeerServiceDep
from app.schemas.hub_job import HubBatchPayload, HubBatchResultRequest
from app.schemas.peer import PeerActivationResponse, PeerAdminCreateRequest, PeerAdminResponse

router = APIRouter()


@router.post(
    "/admin",
    response_model=PeerAdminResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a pending peer record (admin only)",
)
async def create_peer(
    payload: PeerAdminCreateRequest,
    peer_service: PeerServiceDep,
    admin_user: AdminRequired,
):
    """Admin creates a pending peer record for a CLIENT user."""
    return await peer_service.create_pending(
        user_id=payload.user_id,
        name=payload.name,
        region=payload.region,
        tier=payload.tier,
        admin_user=admin_user,
    )


@router.post(
    "/{peer_id}/activate",
    response_model=PeerActivationResponse,
    summary="Activate a pending peer and reveal its API token",
)
async def activate_peer(
    peer_id: int,
    peer_service: PeerServiceDep,
    current_user: CurrentUser,
):
    """The peer's owning user activates it and receives the API token once."""
    return await peer_service.activate(peer_id, current_user)


@router.get(
    "/batches/next",
    response_model=HubBatchPayload | None,
    status_code=status.HTTP_200_OK,
    summary="Peer poll for the next batch",
)
async def poll_next_batch(
    peer: PeerDep,
    peer_service: PeerServiceDep,
    hub_job_service: HubJobServiceDep,
    response: Response,
    x_peer_version: str | None = Header(None, alias="X-Peer-Version"),
):
    """Authenticated peer polls for work. Records poll as heartbeat."""
    await peer_service.record_poll(peer.id, x_peer_version)
    payload = await hub_job_service.get_next_batch_for_peer(peer)
    if payload is None:
        response.status_code = status.HTTP_204_NO_CONTENT
        return None
    return payload


@router.post(
    "/batches/{batch_id}/result",
    status_code=status.HTTP_200_OK,
    summary="Peer submits an anonymized batch result",
)
async def submit_batch_result(
    batch_id: int,
    result: HubBatchResultRequest,
    peer: PeerDep,
    hub_job_service: HubJobServiceDep,
):
    """Authenticated peer returns the anonymized CSV for a batch it was assigned."""
    await hub_job_service.submit_batch_result(batch_id, result.csv, peer)
    return {"message": "Batch result accepted"}
