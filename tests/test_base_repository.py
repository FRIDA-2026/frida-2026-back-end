import pytest
from sqlalchemy import select
from app.models.user import User, UserRole
from app.repositories.user import UserRepository
from app.core.security import get_password_hash
from app.core.exceptions import QueryValidationException
from .conftest import async_session_test

# UserRepository is used as a concrete implementation of BaseRepository
# to test all generic methods without creating a separate test model.

def make_repo(session):
    return UserRepository(session)

def make_user(**kwargs):
    defaults = dict(
        email="base@test.com",
        first_name="Base",
        middle_name=None,
        last_name="Test",
        hashed_password=get_password_hash("password123"),
        security_question="Q",
        hashed_security_answer=get_password_hash("a"),
        is_active=True,
        role=UserRole.CLIENT,
    )
    defaults.update(kwargs)
    return User(**defaults)


#cast values

@pytest.mark.asyncio
async def test_cast_value_too_long():
    """Covers: raise QueryValidationException('Filter value too long')"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.email
        with pytest.raises(QueryValidationException) as exc:
            repo.cast_value(column, "a" * 201)
    assert "too long" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_cast_value_null_string():
    """Covers: value.lower() == 'null' → return None"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.email
        result = repo.cast_value(column, "null")
    assert result is None


@pytest.mark.asyncio
async def test_cast_value_boolean_false():
    """Covers: value.lower() in {'false', '0'} → return False"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.is_active
        assert repo.cast_value(column, "false") is False
        assert repo.cast_value(column, "0") is False


@pytest.mark.asyncio
async def test_cast_value_boolean_invalid():
    """Covers: raise ValueError() for invalid boolean"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.is_active
        with pytest.raises(QueryValidationException) as exc:
            repo.cast_value(column, "maybe")
    assert "invalid" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_cast_value_integer():
    """Covers: isinstance(column_type, Integer) → return int(value)"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.id
        result = repo.cast_value(column, "42")
    assert result == 42


@pytest.mark.asyncio
async def test_cast_value_invalid_integer():
    """Covers: except (ValueError, TypeError) → raise QueryValidationException"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.id
        with pytest.raises(QueryValidationException) as exc:
            repo.cast_value(column, "not_an_int")
    assert "invalid" in exc.value.message.lower()


#apply filters

@pytest.mark.asyncio
async def test_apply_filters_too_many_filters():
    """Covers: raise QueryValidationException('Too many filters')"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        filters = {f"field{i}": "val" for i in range(6)}
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, filters)
    assert "too many filters" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_filters_invalid_syntax():
    """Covers: operator not in SUPPORTED_OPERATORS"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"email__invalid_op": "test"})
    assert "operator not supported" in exc.value.message.lower()

@pytest.mark.asyncio
async def test_apply_filters_invalid_field():
    """Covers: field_name not in filterable_fields, raise QueryValidationException"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"nonexistent_field": "value"})
    assert "invalid filter field" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_filters_too_many_values():
    """Covers: len(value) > MAX_VALUES_PER_FILTER, raise QueryValidationException"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"email": [f"val{i}@test.com" for i in range(11)]})
    assert "too many values" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_filters_eq_null():
    """Covers: typed_values is None, query.where(column.is_(None))"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email": "null"})
    assert result is not None


@pytest.mark.asyncio
async def test_apply_filters_like_operator():
    """Covers: operator == 'like' , query.where(column.ilike(...))"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email__like": "test"})
    assert result is not None


@pytest.mark.asyncio
async def test_apply_filters_like_with_list_raises():
    """Covers: LIKE does not support multiple values"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"email__like": ["a@test.com", "b@test.com"]})
    assert "like" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_filters_like_non_string_raises():
    """Covers: LIKE only allowed for strings"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        original = repo.filterable_fields
        repo.filterable_fields = ["id"]

        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"id__like": "123"})

        repo.filterable_fields = original

    assert "strings" in exc.value.message.lower()

@pytest.mark.asyncio
async def test_apply_filters_unsupported_operator():
    """Covers: operator not in SUPPORTED_OPERATORS"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"email__unknown": "test@test.com"})
    assert "operator not supported" in exc.value.message.lower()


#apply sorting

@pytest.mark.asyncio
async def test_apply_sorting_invalid_field():
    """Covers: sort_by not in sortable_fields , raise QueryValidationException"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_sorting(query, "invalid_field", "asc")
    assert "invalid sortable field" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_sorting_invalid_order():
    """Covers: order not in {'asc', 'desc'} , raise QueryValidationException"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_sorting(query, "email", "invalid_order")
    assert "invalid sorting order" in exc.value.message.lower()


@pytest.mark.asyncio
async def test_apply_sorting_desc():
    """Covers: column.desc() branch"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_sorting(query, "email", "desc")
    assert result is not None


@pytest.mark.asyncio
async def test_apply_sorting_asc():
    """Covers: column.asc() branch"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_sorting(query, "email", "asc")
    assert result is not None


#crud

@pytest.mark.asyncio
async def test_create_with_model_instance():
    """Covers: else: db_obj = obj_in branch in create()"""
    async with async_session_test() as session:
        repo = make_repo(session)
        user = make_user(email="instance@test.com")
        result = await repo.create(user)
        await session.commit()

    assert result.email == "instance@test.com"


@pytest.mark.asyncio
async def test_delete_record(test_user):
    """Covers: await self.db.delete(db_obj) / await self.db.flush()"""
    async with async_session_test() as session:
        repo = make_repo(session)
        user = await session.get(User, test_user.id)
        await repo.delete(user)
        await session.commit()

        deleted = await session.get(User, test_user.id)

    assert deleted is None

@pytest.mark.asyncio
async def test_cast_value_float():
    """Covers: isinstance(column_type, Float) , return float(value)"""
    async with async_session_test() as session:
        repo = make_repo(session)
        
        from unittest.mock import MagicMock
        from sqlalchemy.sql.sqltypes import Float
        mock_column = MagicMock()
        mock_column.type = Float()

        result = repo.cast_value(mock_column, "3.14")

    assert result == 3.14

@pytest.mark.asyncio
async def test_cast_value_datetime():
    """Covers: isinstance(column_type, DateTime) , return datetime.fromisoformat(value)"""
    async with async_session_test() as session:
        repo = make_repo(session)

        from unittest.mock import MagicMock
        from sqlalchemy.sql.sqltypes import DateTime
        mock_column = MagicMock()
        mock_column.type = DateTime()

        result = repo.cast_value(mock_column, "2024-01-01T00:00:00")

    assert result.year == 2024

@pytest.mark.asyncio
async def test_cast_value_date():
    """Covers: isinstance(column_type, Date) , return date.fromisoformat(value)"""
    async with async_session_test() as session:
        repo = make_repo(session)

        from unittest.mock import MagicMock
        from sqlalchemy.sql.sqltypes import Date
        mock_column = MagicMock()
        mock_column.type = Date()

        result = repo.cast_value(mock_column, "2024-01-01")

    assert result.year == 2024

@pytest.mark.asyncio
async def test_apply_filters_attribute_error():
    """Covers: except AttributeError , raise QueryValidationException('Invalid filter field')"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        original = repo.filterable_fields
        repo.filterable_fields = ["ghost_field"]

        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"ghost_field": "value"})

        repo.filterable_fields = original

    assert "invalid filter field" in exc.value.message.lower()

@pytest.mark.asyncio
async def test_apply_filters_ilike_operator():
    """Covers: else branch → column.ilike('%value%')"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email__ilike": "test"})
    assert result is not None

@pytest.mark.asyncio
async def test_apply_filters_comparison_operators():
    """Covers: operator in ('gt', 'gte', 'lt', 'lte') happy path"""
    async with async_session_test() as session:
        repo = make_repo(session)
        repo.filterable_fields = ["id"]

        query = select(User)
        result = repo.apply_filters(query, {"id__gte": "1"})

    assert result is not None

@pytest.mark.asyncio
async def test_apply_filters_comparison_with_list_raises():
    """Covers: Comparison operators do not support multiple values"""
    async with async_session_test() as session:
        repo = make_repo(session)
        repo.filterable_fields = ["id"]

        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"id__gte": ["1", "2"]})

    assert "multiple values" in exc.value.message.lower()

@pytest.mark.asyncio
async def test_apply_filters_comparison_with_null_raises():
    """Covers: Comparison operators do not support null"""
    async with async_session_test() as session:
        repo = make_repo(session)
        repo.filterable_fields = ["id"]

        query = select(User)
        with pytest.raises(QueryValidationException) as exc:
            repo.apply_filters(query, {"id__gte": "null"})

    assert "null" in exc.value.message.lower()

@pytest.mark.asyncio
async def test_apply_filters_neq_with_value():
    """Covers: operator == 'neq', column != typed_values"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email__neq": "test@test.com"})
    assert result is not None

@pytest.mark.asyncio
async def test_apply_filters_neq_with_list():
    """Covers: operator == 'neq', column.notin_(typed_values)"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email__neq": ["a@test.com", "b@test.com"]})
    assert result is not None

@pytest.mark.asyncio
async def test_apply_filters_neq_with_null():
    """Covers: operator == 'neq', column.isnot(None)"""
    async with async_session_test() as session:
        repo = make_repo(session)
        query = select(User)
        result = repo.apply_filters(query, {"email__neq": "null"})
    assert result is not None

@pytest.mark.asyncio
async def test_cast_value_boolean_native_true():
    """Covers: isinstance(value, bool) → return value"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.is_active
        assert repo.cast_value(column, True) is True
        assert repo.cast_value(column, False) is False

@pytest.mark.asyncio
async def test_cast_value_boolean_native_int():
    """Covers: isinstance(value, int) → return bool(value)"""
    async with async_session_test() as session:
        repo = make_repo(session)
        column = User.is_active
        assert repo.cast_value(column, 1) is True
        assert repo.cast_value(column, 0) is False