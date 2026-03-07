from fastapi import APIRouter
from app.schemas.user.request import UserCreate
from app.api.v1.dependencies.services import UserServiceDep
from app.api.v1.dependencies.permissions import AdminRequired

router = APIRouter()

@router.post("/create-user", summary="DEBUG - Create User Whithout email activation")
async def create_user_debug(
    user_in: UserCreate,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    DEBUG - Create User Whithout email activation
    """
    return await user_service.create_user_debug(user_in)