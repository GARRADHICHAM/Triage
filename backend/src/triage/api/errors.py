"""Map exceptions to RFC 9457 "Problem Details" responses (``application/problem+json``).

Rules:
- 4xx: the message is safe to show and is returned in ``detail``.
- 5xx: a generic message only; the real cause is logged with the request id.
- Validation errors never echo the submitted input back (it may contain personal data).
"""

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from triage.api.middleware import REQUEST_ID_HEADER
from triage.errors import (
    ConflictError,
    ExternalServiceError,
    InvalidInputError,
    NotFoundError,
    TriageError,
)
from triage.logging import get_logger

PROBLEM_MEDIA_TYPE = "application/problem+json"

_STATUS_BY_ERROR: dict[type[TriageError], HTTPStatus] = {
    NotFoundError: HTTPStatus.NOT_FOUND,
    ConflictError: HTTPStatus.CONFLICT,
    InvalidInputError: HTTPStatus.UNPROCESSABLE_ENTITY,
    ExternalServiceError: HTTPStatus.SERVICE_UNAVAILABLE,
}
_VALIDATION_ERROR_HIDDEN_KEYS = frozenset({"input", "ctx", "url"})

logger = get_logger(__name__)


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    code: str
    request_id: str | None = None


def problem_response(
    request: Request,
    *,
    status: HTTPStatus,
    code: str,
    detail: str | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    request_id: str | None = getattr(request.state, "request_id", None)
    problem = Problem(
        title=status.phrase,
        status=status.value,
        detail=detail,
        instance=request.url.path,
        code=code,
        request_id=request_id,
    )
    # Set the header here too: responses built by Starlette's outermost
    # ServerErrorMiddleware (unhandled 500s) bypass RequestContextMiddleware.
    headers = {REQUEST_ID_HEADER: request_id} if request_id else None
    return JSONResponse(
        content=problem.model_dump(exclude_none=True) | (extensions or {}),
        status_code=status.value,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


def _status_for(exc: TriageError) -> HTTPStatus:
    for cls in type(exc).__mro__:
        if cls in _STATUS_BY_ERROR:
            return _STATUS_BY_ERROR[cls]
    return HTTPStatus.INTERNAL_SERVER_ERROR


async def _handle_triage_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, TriageError)  # noqa: S101 - narrowed by registration
    status = _status_for(exc)
    if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        logger.error("request_failed", error_code=exc.code, error=exc.message, **exc.details)
        detail = "A dependency is temporarily unavailable." if status == 503 else None
        return problem_response(request, status=status, code=exc.code, detail=detail)
    return problem_response(request, status=status, code=exc.code, detail=exc.message)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - narrowed by registration
    status = HTTPStatus(exc.status_code)
    detail = exc.detail if isinstance(exc.detail, str) else None
    response = problem_response(
        request, status=status, code=status.phrase.lower().replace(" ", "_"), detail=detail
    )
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - narrowed by registration
    errors = [
        {k: v for k, v in err.items() if k not in _VALIDATION_ERROR_HIDDEN_KEYS}
        for err in exc.errors()
    ]
    return problem_response(
        request,
        status=HTTPStatus.UNPROCESSABLE_ENTITY,
        code="request_validation_error",
        detail="The request is invalid.",
        extensions={"errors": jsonable_encoder(errors)},
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled_exception", exc_info=exc)
    return problem_response(request, status=HTTPStatus.INTERNAL_SERVER_ERROR, code="internal_error")


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(TriageError, _handle_triage_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
