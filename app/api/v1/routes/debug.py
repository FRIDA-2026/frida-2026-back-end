from fastapi import APIRouter
from app.schemas.user.request import UserCreate
from app.api.v1.dependencies.services import UserRepositoryDep, AnonymizationServiceDep
from app.api.v1.dependencies.permissions import AdminRequired
from app.services.debug import create_user_debug, anonymize_file_debug
from fastapi import  UploadFile, File, Form


router = APIRouter()

@router.post("/create-user", summary="DEBUG - Create User Without email activation")
async def create_user_debug_route(
    user_in: UserCreate,
    user_repository: UserRepositoryDep,
    admin_user: AdminRequired
):
    """
    DEBUG - Create User Without email activation
    """
    return await create_user_debug(user_in, user_repository)

@router.post("/anonymize/proportional", summary="DEBUG - Anonymize CSV with Proportional Masking")
async def anonymize_proportional_debug(
    admin_user: AdminRequired,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    columns: str = Form(..., description='Comma separated: "Email,Name"'),
    alpha: float = Form(...)
):
    """
    DEBUG - Upload a CSV and download it anonymized using Proportional Masking
    """
    column_list = [c.strip() for c in columns.split(",") if c.strip()]
    return await anonymize_file_debug(
        file=file,
        service=service,
        method="proportional",
        params={"alpha": alpha},
        columns=column_list
    )
 
 
@router.post("/anonymize/structure-aware", summary="DEBUG - Anonymize CSV with Structure Aware Masking")
async def anonymize_structure_aware_debug(
    admin_user: AdminRequired,
    service: AnonymizationServiceDep,
    file: UploadFile = File(...),
    columns: str = Form(..., description='Comma separated: "Email,Name"'),
    p: int = Form(...),
    q: int = Form(...)
):
    """
    DEBUG - Upload a CSV and download it anonymized using Structure Aware Masking
    """
    column_list = [c.strip() for c in columns.split(",") if c.strip()]
    return await anonymize_file_debug(
        file=file,
        service=service,
        method="structure_aware",
        params={"p": p, "q": q},
        columns=column_list
    )
 
 