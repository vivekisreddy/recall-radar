"""One error shape for the whole API:

    {"error": {"code": "email_taken", "message": "...", "request_id": "...", "details"?: ...}}

Routes raise `ApiError` with a stable, machine-readable `code` the frontend can branch on.
Framework errors (404 for an unknown route, 422 validation, crashes) are mapped to the same shape.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException  # also catches 404s for unknown routes

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
        details: object = None,
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.headers, self.details = headers, details


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
    details: object = None,
) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message}}
    request_id = getattr(request.state, "request_id", None)
    if request_id:
        body["error"]["request_id"] = request_id
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status, content=body, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        return error_response(
            request, exc.status, exc.code, exc.message, headers=exc.headers, details=exc.details
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        # Keep headers (e.g. WWW-Authenticate on 401, Allow on 405).
        return error_response(
            request,
            exc.status_code,
            f"http_{exc.status_code}",
            str(exc.detail),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(
            request, 422, "validation_error", "Invalid request", details=_jsonable(exc.errors())
        )

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", extra={"path": request.url.path})
        return error_response(request, 500, "internal_error", "Something went wrong")


def _jsonable(errors: list) -> list:
    """Validation errors can carry non-JSON values (tuples, exceptions in ctx); clean them up."""

    def clean(v: object) -> object:
        if isinstance(v, tuple | list):
            return [clean(x) for x in v]
        return v if isinstance(v, str | int | float | None) else str(v)

    # `input` can echo a submitted password back to the client and into logs: never return it.
    return [{k: clean(v) for k, v in e.items() if k not in ("ctx", "input")} for e in errors]
