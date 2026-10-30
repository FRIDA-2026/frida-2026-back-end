from app.schemas.dataset.response import ColumnSuggestionResponse

# TODO: replace with the Laya model once it is integrated. Until then the
# predictor just flags the first MOCK_ANONYMIZE_COUNT columns of the dataset.
MOCK_ANONYMIZE_COUNT = 3


class ColumnSuggestionPredictor:
    """Decides which dataset columns should be anonymized."""

    def predict(self, columns: list[str]) -> list[ColumnSuggestionResponse]:
        return [
            ColumnSuggestionResponse(column_name=name, should_anonymize=index < MOCK_ANONYMIZE_COUNT)
            for index, name in enumerate(columns)
        ]
