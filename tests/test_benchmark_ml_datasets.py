from pathlib import Path

import pandas as pd
import pytest

from benchmark.run_processing_benchmark import (
    DatasetSpec,
    decode_anonymized_categories,
    encode_categories_for_anonymization,
    ml_column_types,
    validate_ml_artifact,
)


def _acs_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "AGEP": [21.0, 65.0],
            "COW": pd.Series(["4.0", "2.0"], dtype="string"),
            "MAR": pd.Series(["5.0", "1.0"], dtype="string"),
            "WKHP": [20.0, 40.0],
            "SEX": pd.Series(["1.0", "2.0"], dtype="string"),
            "income_label": [False, True],
        }
    )


def test_acs_category_tokens_round_trip_without_changing_ml_artifact() -> None:
    original = _acs_frame()
    spec = DatasetSpec("acs_income", Path("California.csv"))
    categorical, numerical = ml_column_types(spec, original)

    encoded, reverse_maps = encode_categories_for_anonymization(original, categorical)
    decoded = decode_anonymized_categories(encoded.to_csv(index=False).encode(), reverse_maps)

    assert categorical == ["COW", "MAR", "SEX"]
    assert numerical == ["AGEP", "WKHP"]
    assert encoded["SEX"].str.startswith("__BENCHMARK_CATEGORY__SEX__").all()
    assert decoded["SEX"].tolist() == original["SEX"].tolist()
    assert decoded["MAR"].tolist() == original["MAR"].tolist()
    validate_ml_artifact(original, decoded, categorical)


def test_decode_rejects_category_not_present_in_uploaded_domain() -> None:
    original = _acs_frame()
    encoded, reverse_maps = encode_categories_for_anonymization(original, ["SEX"])
    encoded.loc[0, "SEX"] = "unexpected"

    with pytest.raises(ValueError, match="Unexpected anonymized categories"):
        decode_anonymized_categories(encoded.to_csv(index=False).encode(), reverse_maps)


def test_validation_rejects_changed_target() -> None:
    original = _acs_frame()
    anonymized = original.copy()
    anonymized["income_label"] = [True, False]

    with pytest.raises(ValueError, match="changed the target column"):
        validate_ml_artifact(original, anonymized, ["COW", "MAR", "SEX"])
