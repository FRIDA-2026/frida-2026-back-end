from sqlalchemy.exc import IntegrityError

from app.core.exceptions import ConflictException
from app.core.security import get_password_hash
from app.models.user import UserRole, UserStatus
from app.repositories.user import UserRepository
from app.schemas.user.request import UserCreate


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
