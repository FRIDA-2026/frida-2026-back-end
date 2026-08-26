"""Tests for the privacy profile read endpoints and the built-in profiles seed.

Scope note: PrivacyProfile only supports read endpoints (GET /profiles,
GET /profiles/{id}) plus the seed script. There is no POST/PUT/DELETE and no
/profiles/builtin endpoint -- every profile that will ever exist is one of the
three built-in profiles created by scripts/seed.py.
"""

import pytest
from sqlalchemy import select

from app.models.privacy_profile import PrivacyLevel, PrivacyProfile
from scripts.seed import _seed_builtin_privacy_profiles
from tests.conftest import async_session_test

# ── Local fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def privacy_profile_factory():
    """Factory fixture that creates a PrivacyProfile with sensible defaults."""

    async def _make(**kwargs):
        defaults = {
            "name": "Test Profile",
            "level": PrivacyLevel.BALANCED,
            "strategy_params": {"epsilon": 5.0},
            "is_builtin": True,
            "is_active": True,
            "owner_id": None,
        }
        defaults.update(kwargs)
        async with async_session_test() as session:
            profile = PrivacyProfile(**defaults)
            session.add(profile)
            await session.commit()
            await session.refresh(profile)
            return profile

    return _make


# ── API endpoint tests ───────────────────────────────────────────────────────


class TestPrivacyProfilesAPI:
    async def test_list_profiles_authenticated(self, client, normal_user_token_headers, privacy_profile_factory):
        """GET /profiles returns all profiles for any authenticated user."""
        await privacy_profile_factory(name="High Privacy", level=PrivacyLevel.HIGH_PRIVACY)
        await privacy_profile_factory(name="Balanced", level=PrivacyLevel.BALANCED)

        response = await client.get("/api/v1/profiles/", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        assert {item["name"] for item in data["items"]} == {"High Privacy", "Balanced"}

    async def test_list_profiles_empty(self, client, normal_user_token_headers):
        """GET /profiles returns an empty list when no profiles exist."""
        response = await client.get("/api/v1/profiles/", headers=normal_user_token_headers)

        assert response.status_code == 200
        assert response.json()["items"] == []

    async def test_list_profiles_requires_auth(self, client):
        """GET /profiles returns 401 without a token."""
        response = await client.get("/api/v1/profiles/")
        assert response.status_code == 401

    async def test_get_profile_success(self, client, normal_user_token_headers, privacy_profile_factory):
        """GET /profiles/{id} returns the profile's full data, matching PrivacyProfileResponse."""
        profile = await privacy_profile_factory(
            name="High Utility", level=PrivacyLevel.HIGH_UTILITY, strategy_params={"epsilon": 15.0}
        )

        response = await client.get(f"/api/v1/profiles/{profile.id}", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == profile.id
        assert data["name"] == "High Utility"
        assert data["level"] == "HIGH_UTILITY"
        assert data["strategy_params"] == {"epsilon": 15.0}
        assert data["is_builtin"] is True
        assert data["is_active"] is True
        assert data["owner_id"] is None

    async def test_get_profile_not_found(self, client, normal_user_token_headers):
        """GET /profiles/{id} returns 404 for a non-existent id."""
        response = await client.get("/api/v1/profiles/99999", headers=normal_user_token_headers)
        assert response.status_code == 404

    async def test_get_profile_requires_auth(self, client):
        """GET /profiles/{id} returns 401 without a token."""
        response = await client.get("/api/v1/profiles/1")
        assert response.status_code == 401


# ── Seed tests ───────────────────────────────────────────────────────────────


class TestSeedBuiltinPrivacyProfiles:
    async def test_seed_creates_three_builtin_profiles(self, db_session):
        """Seeding creates exactly the 3 documented built-in profiles, with the agreed epsilon values."""
        await _seed_builtin_privacy_profiles(db_session)

        result = await db_session.execute(select(PrivacyProfile))
        by_name = {p.name: p for p in result.scalars().all()}

        assert set(by_name) == {"High Privacy", "Balanced", "High Utility"}

        assert by_name["High Privacy"].level == PrivacyLevel.HIGH_PRIVACY
        assert by_name["High Privacy"].strategy_params == {"epsilon": 1.0}

        assert by_name["Balanced"].level == PrivacyLevel.BALANCED
        assert by_name["Balanced"].strategy_params == {"epsilon": 5.0}

        assert by_name["High Utility"].level == PrivacyLevel.HIGH_UTILITY
        assert by_name["High Utility"].strategy_params == {"epsilon": 15.0}

        for profile in by_name.values():
            assert profile.is_builtin is True
            assert profile.is_active is True
            assert profile.owner_id is None

    async def test_seed_is_idempotent(self, db_session):
        """Running the seed twice must not create duplicate rows."""
        await _seed_builtin_privacy_profiles(db_session)
        await _seed_builtin_privacy_profiles(db_session)

        result = await db_session.execute(select(PrivacyProfile))
        profiles = result.scalars().all()

        assert len(profiles) == 3
        assert {p.name for p in profiles} == {"High Privacy", "Balanced", "High Utility"}
