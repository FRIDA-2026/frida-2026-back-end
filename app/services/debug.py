from sqlalchemy.exc import IntegrityError
from app.repositories.user import UserRepository
from app.schemas.user.request import UserCreate
from app.models.user import UserRole, UserStatus
from app.core.security import get_password_hash
from app.core.exceptions import ConflictException
import os
import tempfile
from fastapi import UploadFile
from fastapi.responses import FileResponse
from app.services.anonymization import AnonymizationService
import anyio
from app.schemas.anonymization import MaskingConfig
from starlette.background import BackgroundTask

async def create_user_debug(user_in: UserCreate, repository: UserRepository):
    """
    Create a client account without email activation (debug only).
    """
    user_data = {
        **user_in.model_dump(exclude={"password", "password_confirmation", "security_answer"}),
        "email": user_in.email.strip().lower(),
        "first_name": user_in.first_name.strip(),
        "middle_name": user_in.middle_name.strip() if user_in.middle_name else None,
        "last_name": user_in.last_name.strip(),
        "security_question": user_in.security_question.strip(),
        "hashed_password": get_password_hash(user_in.password),
        "hashed_security_answer": get_password_hash(user_in.security_answer.strip().lower()),
        "role": UserRole.CLIENT,
        "status": UserStatus.ACTIVE,
    }

    try:
        new_user = await repository.create(user_data)
        await repository.db.commit()
        await repository.db.refresh(new_user)
    except IntegrityError as exc:
        await repository.db.rollback()
        if "email" in str(exc.orig).lower():
            raise ConflictException("Email already registered") from exc
        raise

    return new_user

async def anonymize_file_debug(
    file: UploadFile,
    service: AnonymizationService,
    method: str,
    params: dict,
    columns: list[str]
) -> FileResponse:
    input_file = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    input_file.write(await file.read())
    input_file.close()

    output_path = input_file.name.replace(".csv", "_anonymized.csv")
    config = MaskingConfig(method=method, params=params)

    try:
        await anyio.to_thread.run_sync(
            service._process_csv_streaming,
            input_file.name,
            output_path,
            columns,
            config
        )
        
        return FileResponse(
            path=output_path,
            media_type="text/csv",
            filename=f"anonymized_{file.filename}",
            background=BackgroundTask(os.remove, output_path)
        )

    except Exception as e:
        if os.path.exists(output_path):
            os.remove(output_path)
        raise e 
    
    finally:
        if os.path.exists(input_file.name):
            os.remove(input_file.name)