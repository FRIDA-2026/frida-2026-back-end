from fastapi import APIRouter

from app.api.v1.dependencies.database import SessionDep
from app.api.v1.dependencies.permissions import AdminRequired
from app.repositories.user import UserRepository
from app.schemas.user.request import UserCreate
from app.schemas.user.response import UserGetResponse
from app.services.debug import create_user_debug

router = APIRouter()


@router.post(
    "/create-user",
    response_model=UserGetResponse,
    summary="DEBUG - Create User Without email activation",
)
async def create_user_debug_route(user_in: UserCreate, session: SessionDep, admin_user: AdminRequired):
    """
    DEBUG - Create User Without email activation
    """
    user_repository = UserRepository(session)
    return await create_user_debug(user_in, user_repository)
