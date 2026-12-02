"""Domain exception hierarchy.

These exceptions are transport-agnostic: the API layer maps them to HTTP responses
(see ``triage.api.errors``), the worker maps them to retry/fail decisions.
"""

from collections.abc import Mapping
from typing import ClassVar


class TriageError(Exception):
    """Base class for all expected application errors."""

    code: ClassVar[str] = "internal_error"

    def __init__(self, message: str, *, details: Mapping[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, object] = dict(details or {})


class NotFoundError(TriageError):
    code = "not_found"


class ConflictError(TriageError):
    """The request is valid but conflicts with the current state (e.g. draft already sent)."""

    code = "conflict"


class InvalidInputError(TriageError):
    """Input passed schema validation but violates a business rule."""

    code = "invalid_input"


class DatasetError(TriageError):
    """A source dataset is missing, corrupted or does not match its expected schema."""

    code = "dataset_error"


class ExternalServiceError(TriageError):
    """A dependency (LLM provider, database, ...) failed or timed out."""

    code = "external_service_error"
