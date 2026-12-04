"""Centralized domain exceptions and FastAPI exception handlers."""

from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.logging import get_logger

logger = get_logger(__name__)


class AppException(Exception):
    """Base exception for all expected domain and application errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "APP_ERROR",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
        self.headers = headers


class AuthenticationError(AppException):
    """Raised when credentials or tokens are invalid."""

    def __init__(self, message: str = "Invalid authentication credentials") -> None:
        super().__init__(
            message,
            code="AUTHENTICATION_ERROR",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )


class AuthorizationError(AppException):
    """Raised when an authenticated user lacks permission."""

    def __init__(self, message: str = "You do not have permission to access this resource") -> None:
        super().__init__(
            message,
            code="AUTHORIZATION_ERROR",
            status_code=status.HTTP_403_FORBIDDEN,
        )


class ConflictError(AppException):
    """Raised when creating or updating a duplicate resource."""

    def __init__(self, message: str = "Resource conflict") -> None:
        super().__init__(
            message,
            code="CONFLICT",
            status_code=status.HTTP_409_CONFLICT,
        )


class NotFoundError(AppException):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__(
            message,
            code="NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
        )


class UnsupportedFileError(AppException):
    """Raised when an uploaded file fails type, magic-byte, or size validation."""

    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            code="UNSUPPORTED_FILE",
            status_code=status.HTTP_400_BAD_REQUEST,
        )


class ScannedPDFError(AppException):
    """Raised when a PDF has no selectable text layer and requires OCR."""

    def __init__(
        self,
        message: str = (
            "This PDF appears to be scanned or image-only with no selectable text layer. "
            "OCR is required, and OCR is currently unavailable in this environment. "
            "Please upload a text-based PDF or DOCX resume."
        ),
    ) -> None:
        super().__init__(
            message,
            code="OCR_REQUIRED",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )


class RateLimitExceededError(AppException):
    """Raised when an endpoint exceeds its configured Redis rate limit."""

    def __init__(
        self,
        retry_after: int,
        message: str = "Too many requests. Please try again later.",
    ) -> None:
        safe_retry = max(1, int(retry_after))
        super().__init__(
            message,
            code="RATE_LIMIT_EXCEEDED",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            details={"retry_after_seconds": safe_retry},
            headers={"Retry-After": str(safe_retry)},
        )


class ServiceUnavailableError(AppException):
    """Raised when a required backing dependency is unavailable in fail-closed mode."""

    def __init__(self, message: str = "Service temporarily unavailable") -> None:
        super().__init__(
            message,
            code="SERVICE_UNAVAILABLE",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )


def _error_payload(
    request: Request,
    *,
    code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    request_id = getattr(request.state, "request_id", None)
    payload: dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
        }
    }
    if details is not None:
        payload["error"]["details"] = details
    return payload


def build_app_exception_response(request: Request, exc: AppException) -> JSONResponse:
    """Construct the canonical JSON error response for an AppException."""
    headers: dict[str, str] = dict(exc.headers or {})
    if exc.status_code == 401 and "WWW-Authenticate" not in headers:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(
            request,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        ),
        headers=headers or None,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        return build_app_exception_response(request, exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        formatted_errors = [
            {
                "field": ".".join(str(part) for part in err["loc"] if part != "body"),
                "message": err["msg"],
                "type": err["type"],
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=_error_payload(
                request,
                code="VALIDATION_ERROR",
                message="Request validation failed",
                details=formatted_errors,
            ),
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(
                request,
                code="HTTP_ERROR",
                message=str(exc.detail),
            ),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", path=request.url.path, method=request.method)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_error_payload(
                request,
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal error occurred",
            ),
        )
