from app.schemas.anonymization import parse_form_columns


class TestParseFormColumns:
    """Unit tests for the form-column parser (comma-separated vs pre-split)."""

    def test_single_comma_separated_string_is_split(self):
        assert parse_form_columns(["age,city,name"]) == ["age", "city", "name"]

    def test_comma_separated_values_are_stripped(self):
        assert parse_form_columns(["age , city ,  name"]) == ["age", "city", "name"]

    def test_comma_separated_drops_empty_tokens(self):
        # Trailing/duplicate commas must not produce empty column names.
        assert parse_form_columns(["age,,city,"]) == ["age", "city"]

    def test_single_column_without_comma(self):
        assert parse_form_columns(["age"]) == ["age"]

    def test_already_split_list_is_passed_through_and_stripped(self):
        # Multiple elements: the comma-join branch is skipped, each is stripped.
        assert parse_form_columns([" age ", "city"]) == ["age", "city"]

    def test_already_split_list_with_comma_element_is_not_resplit(self):
        # More than one element -> not the single-string case, so no re-splitting.
        assert parse_form_columns(["age,city", "name"]) == ["age,city", "name"]
