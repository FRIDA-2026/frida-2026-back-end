from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db

router = APIRouter()

#TO DO
@router.get("/{dataset_id}", summary="#TODO - Get Dataset")
async def get_dataset(dataset_id: int, db: AsyncSession = Depends(get_db)):
    return {"id": dataset_id}