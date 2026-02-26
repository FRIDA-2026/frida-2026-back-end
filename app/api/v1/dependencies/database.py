from fastapi import Depends
from typing import Annotated
from app.core.database import get_db
from sqlalchemy.ext.asyncio import AsyncSession


SessionDep = Annotated[AsyncSession, Depends(get_db)]