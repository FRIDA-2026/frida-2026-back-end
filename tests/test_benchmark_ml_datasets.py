from pathlib import Path

import pandas as pd
import pytest

from benchmark.run_processing_benchmark import (
    DatasetSpec,
    encode_ml_categories,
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


def test_acs_categories_are_explicit_strings_in_ml_artifact() -> None:
    original = _acs_frame()
    spec = DatasetSpec("acs_income", Path("California.csv"))
    categorical, numerical = ml_column_types(spec, original)

    encoded = encode_ml_categories(original, categorical)

    assert categorical == ["COW", "MAR", "SEX"]
    assert numerical == ["AGEP", "WKHP"]
    assert encoded["SEX"].tolist() == ["SEX_1.0", "SEX_2.0"]
    assert encoded["MAR"].tolist() == ["MAR_5.0", "MAR_1.0"]
    assert encoded["AGEP"].equals(original["AGEP"])
    validate_ml_artifact(encoded, encoded.copy(), categorical)


def test_validation_rejects_category_not_present_in_original_domain() -> None:
    original = _acs_frame()
    encoded = encode_ml_categories(original, ["COW", "MAR", "SEX"])
    anonymized = encoded.copy()
    anonymized.loc[0, "SEX"] = "SEX_999"

    with pytest.raises(ValueError, match="outside its original domain"):
        validate_ml_artifact(encoded, anonymized, ["COW", "MAR", "SEX"])


def test_validation_rejects_changed_target() -> None:
    original = _acs_frame()
    anonymized = original.copy()
    anonymized["income_label"] = [True, False]

    with pytest.raises(ValueError, match="changed the target column"):
        validate_ml_artifact(original, anonymized, ["COW", "MAR", "SEX"])
