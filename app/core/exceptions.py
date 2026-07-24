class AppException(Exception):  # noqa: N818  # legacy name, widely subclassed
    status_code: int = 400
    default_code: str = "application_error"

    def __init__(self, message: str, code: str | None = None):
        self.message = message
        self.code = code or self.default_code
        super().__init__(message)


class ValidationException(AppException):
    status_code = 400
    default_code = "validation_error"

    def __init__(self, message: str, code: str | None = None, details: list | None = None):
        self.details = details
        super().__init__(message, code)


class QueryValidationException(ValidationException):
    default_code = "query_validation_error"


class NotFoundException(AppException):
    status_code = 404
    default_code = "not_found"


class ConflictException(AppException):
    status_code = 409
    default_code = "conflict"


class PermissionDeniedException(AppException):
    status_code = 403
    default_code = "forbidden"


class AuthenticationException(AppException):
    status_code = 401
    default_code = "unauthorized"


class EmailAlreadyRegistered(ConflictException):
    default_code = "email_already_registered"


class InvalidActivationToken(AuthenticationException):
    default_code = "invalid_activation_token"


class EntityNotFoundException(NotFoundException):
    default_code = "entity_not_found"

    def __init__(self, entity_name: str):
        message = f"{entity_name} not found"
        super().__init__(message)


class DatasetValidationException(ValidationException):
    default_code = "dataset_validation_error"


class DatasetFileTypeException(ValidationException):
    status_code = 400
    default_code = "dataset_file_type_error"


class MalformedDatasetException(ValidationException):
    default_code = "malformed_dataset"


class FileNotFoundException(NotFoundException):
    default_code = "file_not_found"


class InternalServerException(AppException):
    status_code = 500
    default_code = "internal_server_error"


class ExternalServiceException(AppException):
    status_code = 502
    default_code = "external_service_error"


class ColumnsNotFoundException(ValidationException):
    default_code = "columns_not_found"

    def __init__(self, columns: list[str]):
        self.columns = columns
        super().__init__(f"Columns not found: {columns}")


class AlgorithmNotFoundException(ValidationException):
    default_code = "algorithm_not_found"

    def __init__(self, algorithm: str):
        super().__init__(f"Algorithm '{algorithm}' not found.")


class InvalidPasswordResetToken(AuthenticationException):
    default_code = "invalid_password_reset_token"


class HighCardinalityColumnException(ValidationException):
    default_code = "high_cardinality_column"

    def __init__(self, column: str, distinct_limit: int):
        self.column = column
        self.distinct_limit = distinct_limit
        super().__init__(
            f"Column '{column}' has more than {distinct_limit} distinct values, "
            "too many for differential-privacy randomised response to anonymise "
            "meaningfully. Refusing to leave it unmasked. Pick a lower-cardinality "
            "column or a different method."
        )
