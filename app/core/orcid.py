import httpx
import logging

from app.core.exceptions import ExternalServiceException

logger = logging.getLogger(__name__)

async def validate_orcid_exists(orcid_id: str) -> bool:
    """
    Validates if the given ORCID ID exists by querying the ORCID API.
    Expects the ORCID ID in the format "0000-0002-1825-0097".
    """
    url = f"https://pub.orcid.org/v3.0/{orcid_id}"
    headers = {"Accept": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url, headers=headers)
            if response.status_code == 200:
                return True
            elif response.status_code == 404:
                return False
            
            logger.error(f"ORCID API returned unexpected status {response.status_code}")
            raise ExternalServiceException(f"ORCID API returned status {response.status_code}")
    except (httpx.RequestError, httpx.TimeoutException) as e:
        logger.error(f"Network error connecting to ORCID API: {e}")
        raise ExternalServiceException("Could not connect to ORCID validation service")