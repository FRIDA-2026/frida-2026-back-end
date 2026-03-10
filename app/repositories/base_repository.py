from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.sqltypes import Boolean, Integer, Float, DateTime, Date
from typing import Dict, Any, Generic, TypeVar, Type
from datetime import datetime, date
from app.core.exceptions import QueryValidationException
from app.api.v1.dependencies.query_params import QueryOptions
from sqlalchemy import select as sa_select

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
                raise QueryValidationException("Filter value too long")
    
            if isinstance(value, str) and value.lower() == "null":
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

        except (ValueError, TypeError):
            raise QueryValidationException("Invalid filter value")


    #filter
    def apply_filters(self, query, filters: Dict[str, Any]):

        MAX_FILTERS = 5
        MAX_VALUES_PER_FILTER = 10

        if len(filters) > MAX_FILTERS:
            raise QueryValidationException("Too many filters")

        for raw_field, value in filters.items():

            parts = raw_field.split("__")
            if len(parts) > 2:
                raise QueryValidationException("Invalid filter syntax")
            
            field_name = parts[0]
            operator = parts[1] if len(parts) > 1 else "eq"

            if field_name not in self.filterable_fields:
                raise QueryValidationException("Invalid filter field")

            try:
                column = getattr(self.model, field_name)
            except AttributeError:
                raise QueryValidationException("Invalid filter field")
            
            if isinstance(value, list):

                if len(value) > MAX_VALUES_PER_FILTER:
                    raise QueryValidationException("Too many values for filter")

                typed_values = [self.cast_value(column, v) for v in value]

            else:
                typed_values = self.cast_value(column, value)

            if operator == "eq":

                if isinstance(typed_values, list):
                    query = query.where(column.in_(typed_values))
                else:
                    if typed_values is None:
                        query = query.where(column.is_(None))
                    else:
                        query = query.where(column == typed_values)

            elif operator == "like":

                if isinstance(typed_values, list):
                    raise QueryValidationException("LIKE does not support multiple values")

                if not isinstance(typed_values, str):
                    raise QueryValidationException("LIKE only allowed for strings")
                query = query.where(column.ilike(f"{typed_values}%"))
            else:
                raise QueryValidationException("Operator not supported")

        return query
    

    #sorting
    def apply_sorting(self, query, sort_by: str | None, order: str):

        if not sort_by:
            return query

        if sort_by not in self.sortable_fields:
            raise QueryValidationException("Invalid sortable field")
        
        order = order.lower()

        if order not in {"asc", "desc"}:
            raise QueryValidationException("Invalid sorting order")

        column = getattr(self.model, sort_by)

        return query.order_by(
            column.desc() if order == "desc" else column.asc()
        )

    #pagination
    async def paginate(self, query, limit: int, offset: int):

        count_query = sa_select(func.count()).select_from(self.model)
    
        if query.whereclause is not None:
            count_query = count_query.where(query.whereclause)

        total_result = await self.db.execute(count_query)
        total = total_result.scalar_one()

        data_result = await self.db.execute(
            query.limit(limit).offset(offset)
        )

        return total, data_result.scalars().all()


    #main method
    async def list(self, options: QueryOptions):

        query = select(self.model)
        query = self.apply_filters(query, options.filters)
        query = self.apply_sorting(query, options.sort_by, options.order)

        return await self.paginate(
            query,
            options.limit,
            options.offset
        )
    
    async def create(self, obj_in: Dict[str, Any]) -> T:
        """
        Create a new record from a dictionary of field values.
        """
        if isinstance(obj_in, dict):
            db_obj = self.model(**obj_in)
        else:
            db_obj = obj_in
        
        self.db.add(db_obj)
        await self.db.flush() # flush to get the ID assigned by the db
        return db_obj


    async def update(self, db_obj: T, obj_in: Dict[str, Any]) -> T:
        """
        Update an existing record with new values from a dictionary.
        """
        for field in obj_in:
            if hasattr(db_obj, field):
                setattr(db_obj, field, obj_in[field])

        self.db.add(db_obj)
        await self.db.flush()
        return db_obj
    

    async def delete(self, db_obj: T) -> None:
        """
        Delete a record from the database.
        """
        await self.db.delete(db_obj)
        await self.db.flush()

    
    async def get_by_id(self, id: Any) -> Optional[T]:
        """
        Get a single record by its primary key using the identity map.
        """
        return await self.db.get(self.model, id)