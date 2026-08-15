import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.privacy_profile import PrivacyLevel, PrivacyProfile
from app.models.user import User
from tests.conftest import async_session_test


@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


@pytest.mark.asyncio
async def test_create_privacy_profile_with_defaults(db_session: AsyncSession):
    """A profile created with only the required fields gets the documented defaults."""
    profile = PrivacyProfile(
        name="Custom Profile",
        strategy_params={"epsilon": 1.0},
    )
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)

    assert profile.id is not None
    assert profile.level == PrivacyLevel.BALANCED
    assert profile.is_builtin is False
    assert profile.is_active is True
    assert profile.owner_id is None


@pytest.mark.asyncio
async def test_strategy_params_round_trips_as_dict(db_session: AsyncSession):
    """strategy_params is a JSON column and must survive a round trip as a dict."""
    params = {"k": 5, "suppression_threshold": 0.2, "quasi_identifiers": ["age", "zipcode"]}
    profile = PrivacyProfile(name="K-Anonymity Profile", level=PrivacyLevel.HIGH_PRIVACY, strategy_params=params)
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)

    fetched = await db_session.scalar(select(PrivacyProfile).where(PrivacyProfile.id == profile.id))
    assert fetched is not None
    assert isinstance(fetched.strategy_params, dict)
    assert fetched.strategy_params == params


@pytest.mark.parametrize("level", [PrivacyLevel.HIGH_PRIVACY, PrivacyLevel.BALANCED, PrivacyLevel.HIGH_UTILITY])
@pytest.mark.asyncio
async def test_all_privacy_levels_are_persistable(db_session: AsyncSession, level: PrivacyLevel):
    """All three PrivacyLevel enum members can be stored and read back unchanged."""
    profile = PrivacyProfile(name=f"Profile {level}", level=level, strategy_params={})
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)

    assert profile.level == level


@pytest.mark.asyncio
async def test_builtin_profile_has_no_owner(db_session: AsyncSession):
    """Built-in profiles are not tied to any user: owner_id must accept NULL."""
    profile = PrivacyProfile(
        name="Built-in Balanced",
        level=PrivacyLevel.BALANCED,
        strategy_params={},
        is_builtin=True,
        owner_id=None,
    )
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)

    assert profile.is_builtin is True
    assert profile.owner_id is None
    assert profile.owner is None


@pytest.mark.asyncio
async def test_custom_profile_belongs_to_owner(db_session: AsyncSession, test_user: User):
    """A user-created profile is linked to its owner through owner_id/owner, both directions."""
    profile = PrivacyProfile(
        name="My Custom Profile",
        level=PrivacyLevel.HIGH_UTILITY,
        strategy_params={"epsilon": 3.0},
        is_builtin=False,
        owner_id=test_user.id,
    )
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)

    assert profile.owner_id == test_user.id

    # test_user was created in its own (now-closed) session; load it fresh through
    # db_session before touching its relationships.
    owner_in_session = await db_session.get(User, test_user.id)
    await db_session.refresh(owner_in_session, attribute_names=["privacy_profiles"])
    assert profile in owner_in_session.privacy_profiles

    fetched = await db_session.scalar(select(PrivacyProfile).where(PrivacyProfile.id == profile.id))
    await db_session.refresh(fetched, attribute_names=["owner"])
    assert fetched.owner is not None
    assert fetched.owner.id == test_user.id


@pytest.mark.asyncio
async def test_owner_id_is_set_null_when_owning_user_is_deleted(db_session: AsyncSession, test_user: User):
    """FK is declared with ondelete=SET NULL: deleting the owning user must not delete the profile."""
    # Enables strict Foreign Key enforcement in the in-memory SQLite database
    # so that ON DELETE SET NULL works correctly during the test.
    await db_session.execute(text("PRAGMA foreign_keys=ON"))

    profile = PrivacyProfile(
        name="Orphaned Profile",
        level=PrivacyLevel.BALANCED,
        strategy_params={},
        owner_id=test_user.id,
    )
    db_session.add(profile)
    await db_session.commit()
    await db_session.refresh(profile)
    profile_id = profile.id

    await db_session.delete(test_user)
    await db_session.commit()

    fetched = await db_session.scalar(select(PrivacyProfile).where(PrivacyProfile.id == profile_id))
    assert fetched is not None
    assert fetched.owner_id is None


@pytest.mark.asyncio
async def test_name_and_strategy_params_are_required(db_session: AsyncSession):
    """name and strategy_params are nullable=False; omitting strategy_params must fail at flush time."""
    from sqlalchemy.exc import IntegrityError

    profile = PrivacyProfile(name="Missing strategy_params")
    db_session.add(profile)
    with pytest.raises(IntegrityError):
        await db_session.commit()
