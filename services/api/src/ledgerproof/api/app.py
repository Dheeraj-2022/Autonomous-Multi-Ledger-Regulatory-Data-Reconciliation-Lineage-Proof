"""FastAPI application factory for the L00 inspection API (ADR-0006)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Final

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ledgerproof.api.errors import ApiError, BitemporalUnavailableError
from ledgerproof.api.models.common import ErrorDetail, ErrorResponse
from ledgerproof.api.routes import breaks, documents, golden, meta, runs, status
from ledgerproof.api.settings import ApiSettings
from ledgerproof.api.store import SandboxStore

API_PREFIX: Final = "/api/v1"
_AS_OF: Final = ("as_of_valid", "as_of_system")
_ERROR_RESPONSES: Final[dict[int | str, dict[str, object]]] = {
    400: {"model": ErrorResponse, "description": "invalid_parameter or bitemporal_unavailable"},
    404: {"model": ErrorResponse, "description": "not_found or artifact_unavailable"},
    409: {"model": ErrorResponse, "description": "integrity_mismatch"},
    500: {"model": ErrorResponse, "description": "artifact_malformed"},
}
_DESCRIPTION: Final = (
    "Read-only inspection of Ledgerproof L00 artifacts (ADR-0006). Every value is synthetic "
    "sandbox data or a repository document, labelled in `meta`. No production reconciliation, "
    "policy, approval, audit-chain or write-back capability exists. Supplying `as_of_valid` or "
    "`as_of_system` returns 400 `bitemporal_unavailable`: L00 has no bi-temporal store."
)


def refuse_bitemporal(request: Request) -> None:
    """ADR-0006 decision 2: as_of_* is refused explicitly, never silently ignored."""
    supplied = [name for name in _AS_OF if name in request.query_params]
    if supplied:
        msg = f"{', '.join(supplied)} cannot be honoured: L00 has no bi-temporal store"
        raise BitemporalUnavailableError(msg, "ADR-0006; the exemption retires with L01")


def _error(status: int, code: str, message: str, detail: str | None = None) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message, detail=detail))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


async def _api_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)  # noqa: S101 (registered for ApiError only)
    return _error(exc.status, exc.code, exc.message, exc.detail)


async def _validation_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 (registered for it only)
    problems = "; ".join(
        f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
    )
    return _error(400, "invalid_parameter", "request parameters are invalid", problems)


async def _http_error(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 (registered for it only)
    codes = {404: "not_found", 405: "method_not_allowed"}
    return _error(exc.status_code, codes.get(exc.status_code, "http_error"), str(exc.detail))


async def _headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _publish_real_errors(app: FastAPI) -> None:
    """Drop FastAPI's default 422 from the contract: validation errors are 400 here."""
    default = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = default()
            for operations in schema["paths"].values():
                for operation in operations.values():
                    operation["responses"].pop("422", None)
            for name in ("HTTPValidationError", "ValidationError"):
                schema.get("components", {}).get("schemas", {}).pop(name, None)
        return app.openapi_schema or default()

    app.openapi = openapi  # type: ignore[method-assign]


def create_app(settings: ApiSettings) -> FastAPI:
    app = FastAPI(
        title="Ledgerproof L00 inspection API",
        version="1.0.0",
        description=_DESCRIPTION,
        dependencies=[Depends(refuse_bitemporal)],
        responses=_ERROR_RESPONSES,
        docs_url=None,  # Swagger UI loads JS from a public CDN; the JSON document suffices
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    app.state.store = SandboxStore(settings)
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.middleware("http")(_headers)
    for router in (
        meta.router,
        status.router,
        runs.router,
        breaks.router,
        documents.router,
        golden.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    _publish_real_errors(app)
    return app
