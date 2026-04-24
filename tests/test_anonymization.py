import pytest
import polars as pl
import os
import tempfile

from app.services.anonymization import AnonymizationService



def create_test_csv():
    tmp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".csv")
    tmp_file.close()

    df = pl.DataFrame({
        "firstname": ["joao", "maria", "kaykay", "marcello"],
        "lastname": ["pedro", "clark", "san", "song"],
        "email": ["joao@gmail.com", "maria@gmail.com", "kaynan2993san@gmail.com", "marcello321@gmail.com"],
        "cpf": ["12345678900", "98765432100", "08785939349", "98765432103"]
    })

    df.write_csv(tmp_file.name)
    return tmp_file.name


class MockDataset:
    def __init__(self, path):
        self.file_path = path


class MockDatasetService:
    def __init__(self, path):
        self.path = path

    async def get_dataset(self, *args, **kwargs):
        return MockDataset(self.path)


def build_override_service(path):
    def override():
        return AnonymizationService(
            dataset_repository=None,
            dataset_service=MockDatasetService(path)
        )
    return override


# def print_comparison(input_path, output_path):
#     original = pl.read_csv(input_path)
#     anonymized = pl.read_csv(output_path)

#     print("\n---ORIGINAL---")
#     print(original)

#     print("\n---ANONYMIZED---")
#     print(anonymized)


# tests

@pytest.mark.asyncio
async def test_anonymization_proportional(
    client,
    test_user,
    normal_user_token_headers
):
    from app.main import app
    from app.api.v1.dependencies.services import get_anonymization_service

    input_path = create_test_csv()
    output_path = None

    app.dependency_overrides[get_anonymization_service] = build_override_service(input_path)

    try:
        response = await client.post(
            "/api/v1/anonymization/1/anonymize/proportional",
            headers=normal_user_token_headers,
            json={"columns": ["email", "lastname"], "alpha": 0.5}
        )

        assert response.status_code == 200
        output_path = response.json()["output_path"]
        assert os.path.exists(output_path)

        # print("\n\nRESULT PROPORTIONAL")
        # print_comparison(input_path, output_path)

        df = pl.read_csv(output_path)
        assert "*" in df["email"][0]
        assert "*" in df["lastname"][0]

    finally:
        if get_anonymization_service in app.dependency_overrides:
            del app.dependency_overrides[get_anonymization_service]
        
        for path in [input_path, output_path]:
            if path and os.path.exists(path):
                os.remove(path)


@pytest.mark.asyncio
async def test_anonymization_structure_aware(
    client,
    test_user,
    normal_user_token_headers
):
    input_path = create_test_csv()
    output_path = None

    from app.main import app
    from app.api.v1.dependencies.services import get_anonymization_service

    app.dependency_overrides[get_anonymization_service] = build_override_service(input_path)

    try:
        response = await client.post(
            "/api/v1/anonymization/1/anonymize/structure-aware",
            headers=normal_user_token_headers,
            json={
                "columns": ["cpf", "email"],
                "p": 3,
                "q": 2
            }
        )

        assert response.status_code == 200
        output_path = response.json()["output_path"]
        assert os.path.exists(output_path)

        # print("\n\nRESULT STRUCTURE AWARE")
        # print_comparison(input_path, output_path)

        df = pl.read_csv(output_path)

        cpf = df["cpf"][0]
        assert cpf.startswith("123")
        assert cpf.endswith("00")
        assert "*" in cpf

    finally:
        for path in [input_path, output_path]:
            if path and os.path.exists(path):
                os.remove(path)


@pytest.mark.asyncio
async def test_anonymization_invalid_column(
    client,
    test_user,
    normal_user_token_headers
):
    input_path = create_test_csv()

    from app.main import app
    from app.api.v1.dependencies.services import get_anonymization_service

    app.dependency_overrides[get_anonymization_service] = build_override_service(input_path)

    try:
        response = await client.post(
            "/api/v1/anonymization/1/anonymize/proportional",
            headers=normal_user_token_headers,
            json={
                "columns": ["nonexistent_column"],
                "alpha": 0.5
            }
        )

        assert response.status_code == 400

    finally:
        app.dependency_overrides.clear()
        if input_path and os.path.exists(input_path):
            os.remove(input_path)


@pytest.mark.asyncio
async def test_anonymization_invalid_alpha(
    client,
    test_user,
    normal_user_token_headers
):
    input_path = create_test_csv()

    from app.main import app
    from app.api.v1.dependencies.services import get_anonymization_service

    app.dependency_overrides[get_anonymization_service] = build_override_service(input_path)

    try:
        response = await client.post(
            "/api/v1/anonymization/1/anonymize/proportional",
            headers=normal_user_token_headers,
            json={
                "columns": ["email"],
                "alpha": 1.5
            }
        )

        assert response.status_code == 422

    finally:
        app.dependency_overrides.clear()
        if input_path and os.path.exists(input_path):
            os.remove(input_path)


@pytest.mark.asyncio
async def test_list_algorithms(
    client,
    test_user,
    normal_user_token_headers
):
    response = await client.get(
        "/api/v1/anonymization/algorithms",
        headers=normal_user_token_headers
    )
 
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) > 0
 
    names = [algo["name"] for algo in data]
    assert "proportional" in names
    assert "structure_aware" in names
 
    for algo in data:
        assert "name" in algo
        assert "display_name" in algo
        assert "description" in algo
        assert "params" in algo
 
 
@pytest.mark.asyncio
async def test_list_algorithms_unauthorized(client):
    response = await client.get("/api/v1/anonymization/algorithms")
    assert response.status_code == 401
 
 
@pytest.mark.asyncio
async def test_anon_config_valid_proportional(
    client,
    test_user,
    normal_user_token_headers
):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email", "cpf"],
            "algorithm": "proportional",
            "params": {"alpha": 0.5}
        }
    )
 
    assert response.status_code == 200
    assert response.json()["message"] == "Configuration is valid."
 
 
@pytest.mark.asyncio
async def test_anon_config_valid_structure_aware(
    client,
    test_user,
    normal_user_token_headers
):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email", "cpf"],
            "algorithm": "structure_aware",
            "params": {"p": 3, "q": 2}
        }
    )
 
    assert response.status_code == 200
    assert response.json()["message"] == "Configuration is valid."
 
 
@pytest.mark.asyncio
async def test_anon_config_invalid_algorithm(
    client,
    test_user,
    normal_user_token_headers
):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email"],
            "algorithm": "nonexistent_algorithm",
            "params": {"alpha": 0.5}
        }
    )
 
    assert response.status_code == 400
 
 
@pytest.mark.asyncio
async def test_anon_config_invalid_params(
    client,
    test_user,
    normal_user_token_headers
):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 2.0}
        }
    )
 
    assert response.status_code == 400
    data = response.json()
    assert "details" in data["error"]
    assert data["error"]["details"][0]["field"] == "alpha"
 
 
@pytest.mark.asyncio
async def test_anon_config_unauthorized(client):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 0.5}
        }
    )
 
    assert response.status_code == 401