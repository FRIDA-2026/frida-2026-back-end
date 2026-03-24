import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from app.services.dataset import DatasetService
from app.core.exceptions import DatasetValidationException, InternalServerException

@pytest.mark.asyncio
async def test_service_create_dataset_file_rollback(test_user):
    mock_repo = MagicMock()
    mock_repo.save = AsyncMock(side_effect=Exception("Database crash!"))
    mock_repo.db = AsyncMock()
    
    service = DatasetService(mock_repo)
    
    dataset_in = MagicMock()
    dataset_in.owners = [MagicMock(orcid_id=None)]
    dataset_in.keywords = ["one", "two", "three"]
    dataset_in.image_content = b"fake_bytes"
    dataset_in.image_extension = ".jpg"

    with patch("app.services.dataset.validate_orcid_exists", return_value=True), \
         patch("app.services.dataset.open", MagicMock()), \
         patch("app.services.dataset.os.remove") as mock_os_remove, \
         patch("app.services.dataset.settings.UPLOAD_DIR", MagicMock()), \
         patch("pathlib.Path.exists", return_value=True):
        
        with pytest.raises(InternalServerException):
            await service.create_dataset(test_user.id, dataset_in)

        assert mock_os_remove.called

@pytest.mark.asyncio
async def test_service_validate_orcids_error_handling():
    service = DatasetService(MagicMock())
    owners = [MagicMock(orcid_id="0000-0001-2345-6789")]
    
    with patch("app.services.dataset.validate_orcid_exists", return_value=False):
        with pytest.raises(DatasetValidationException) as exc:
            await service._validate_all_orcids(owners)
        assert "is invalid or does not exist" in str(exc.value)