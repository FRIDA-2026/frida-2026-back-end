import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from app.services.dataset import DatasetService
from app.core.exceptions import DatasetValidationException, InternalServerException
from app.schemas.dataset.request import DatasetCreate, OwnerCreate

@pytest.mark.asyncio
async def test_service_create_dataset_file_rollback(test_user):
    # Setup Mock Repository
    mock_repo = MagicMock()
    mock_repo.save = AsyncMock(side_effect=Exception("Database crash!"))
    mock_repo.db = AsyncMock()
    
    service = DatasetService(mock_repo)
    
    dataset_in = DatasetCreate(
        title="Test Dataset",
        abstract="Test Abstract" * 5,
        description="Test Description",
        keywords=["one", "two", "three"],
        owners=[OwnerCreate(first_name="John", last_name="Doe", orcid_id=None)],
        image_content=b"fake_bytes",
        image_extension=".jpg",
        uploaded_by_user_id=test_user.id
    )

    with patch("app.services.dataset.validate_orcid_exists", return_value=True), \
         patch.object(DatasetService, "_write_file", AsyncMock()), \
         patch.object(DatasetService, "_remove_file", AsyncMock()) as mock_remove_file:
        
        with pytest.raises(InternalServerException):
            await service.create_dataset(test_user.id, dataset_in)

        assert mock_remove_file.called

@pytest.mark.asyncio
async def test_service_validate_orcids_error_handling():
    service = DatasetService(MagicMock())
    owners = [OwnerCreate(first_name="Jane", last_name="Doe", orcid_id="0000-0001-2345-6789")]
    
    with patch("app.services.dataset.validate_orcid_exists", return_value=False):
        with pytest.raises(DatasetValidationException) as exc:
            await service._validate_all_orcids(owners)
        
        assert "is invalid" in str(exc.value)