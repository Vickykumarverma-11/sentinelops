"""Centralised error responses: ``{"error": {"code", "message", "fields"}}``.

Clients never receive exception text, tracebacks, file paths or the input
they sent back: validation problems name the field and the rule only, and an
unexpected exception becomes a fixed ``internal_error`` (logged on the server).
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from sentinelops.api.schemas import ErrorBody, ErrorResponse, FieldProblem

log = logging.getLogger("sentinelops.api")

_HTTP_CODES = {
    404: ("not_found", "No such resource."),
    405: ("method_not_allowed", "This method is not allowed on this resource."),
}


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def _response(status_code: int, code: str, message: str, fields=()) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message, fields=list(fields)))
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, error: ApiError) -> JSONResponse:
        return _response(error.status_code, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        fields = [
            FieldProblem(
                location=".".join(str(part) for part in problem.get("loc", ())),
                message=str(problem.get("msg", "invalid value"))[:200],
            )
            for problem in error.errors()[:10]
        ]
        return _response(422, "invalid_request", "The request is not valid.", fields)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, error: StarletteHTTPException) -> JSONResponse:
        code, message = _HTTP_CODES.get(error.status_code, ("http_error", "Request failed."))
        return _response(error.status_code, code, message)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, error: Exception) -> JSONResponse:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return _response(500, "internal_error", "An unexpected error occurred.")
