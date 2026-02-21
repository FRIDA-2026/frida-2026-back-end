from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.sqltypes import Boolean, Integer, Float, DateTime, Date
from fastapi import HTTPException
from typing import Dict, Any, Generic, TypeVar, Type
from datetime import datetime, date

T = TypeVar("T")


class BaseRepository(Generic[T]):

    filterable_fields: list[str] = []
    sortable_fields: list[str] = []

    def __init__(self, db: AsyncSession, model: Type[T]):
        self.db = db
        self.model = model

    #cast
    def cast_value(self, column, value: str):

        column_type = column.type

        try:
            if isinstance(value, str) and len(value) > 200:
                raise HTTPException(status_code=400, detail="Filter value too long")
    
            if value.lower() == "null":
                return None

            if isinstance(column_type, Boolean):
                if value.lower() in {"true", "1"}:
                    return True
                if value.lower() in {"false", "0"}:
                    return False
                raise ValueError()

            if isinstance(column_type, Integer):
                return int(value)

            if isinstance(column_type, Float):
                return float(value)

            if isinstance(column_type, DateTime):
                return datetime.fromisoformat(value)

            if isinstance(column_type, Date):
                return date.fromisoformat(value)

            return value

        except Exception:
            raise HTTPException(status_code=400,detail="Invalid filter value")

    #filter
    def apply_filters(self, query, filters: Dict[str, Any]):

        if len(filters) > 5:
            raise HTTPException(status_code=400,detail="Too many filters")

        for raw_field, value in filters.items():

            parts = raw_field.split("__")
            field_name = parts[0]
            operator = parts[1] if len(parts) > 1 else "eq"

            if field_name not in self.filterable_fields:
                raise HTTPException(status_code=400,detail="Invalid filter field")

            column = getattr(self.model, field_name)
            

            typed_value = self.cast_value(column, value)

            if operator == "eq":
                if typed_value is None:
                    query = query.where(column.is_(None))
                else:
                    query = query.where(column == typed_value)

            elif operator == "like":
                if not isinstance(typed_value, str):
                    raise HTTPException(status_code=400,detail="LIKE operator only allowed for strings")
                query = query.where(column.ilike(f"{typed_value}%"))

            else:
                raise HTTPException(status_code=400,detail="Operator not supported")

        return query

    #sorting
    def apply_sorting(self, query, sort_by: str | None, order: str):

        if not sort_by:
            return query

        if sort_by not in self.sortable_fields:
            raise HTTPException(status_code=400,detail="Invalid Operator")

        if order not in {"asc", "desc"}:
            raise HTTPException(status_code=400,detail="Invalid sorting order")

        column = getattr(self.model, sort_by)

        return query.order_by(
            column.desc() if order == "desc" else column.asc()
        )

    #pagination
    async def paginate(self, query, limit: int, offset: int):

        count_query = select(func.count()).select_from(
            query.order_by(None).subquery()
        )

        total_result = await self.db.execute(count_query)
        total = total_result.scalar_one()

        data_result = await self.db.execute(
            query.limit(limit).offset(offset)
        )

        return total, data_result.scalars().all()

    #main method
    async def list(self, params, filters: Dict[str, Any]):

        query = select(self.model)

        query = self.apply_filters(query, filters)
        query = self.apply_sorting(query, params.sort_by, params.order)

        return await self.paginate(
            query,
            params.limit,
            params.offset
        )