from app.core.exceptions import EntityNotFoundException
from app.repositories.privacy_profile import PrivacyProfileRepository
from app.schemas.pagination import PaginatedResponse, QueryOptions
from app.schemas.privacy_profile import PrivacyProfileResponse


class PrivacyProfileService:
    def __init__(self, repository: PrivacyProfileRepository):
        self.repository = repository

    async def list_profiles(self, options: QueryOptions) -> PaginatedResponse[PrivacyProfileResponse]:
        """List privacy profiles. Any authenticated user can list all of them."""
        total, items = await self.repository.list(options)
        return PaginatedResponse(total=total, limit=options.limit, offset=options.offset, items=items)

    async def get_profile(self, profile_id: int) -> PrivacyProfileResponse:
        """Get a privacy profile by id. Any authenticated user can view any profile."""
        profile = await self.repository.get_by_id(profile_id)
        if not profile:
            raise EntityNotFoundException("PrivacyProfile")
        return profile
