"""How every REST error is rendered: {"detail": {"status", "code", "message"}}."""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from server.models.insight_vocabulary import ToolInputError
from server.services.error_contract import http_error_contract, route_error_contract
from server.services.exceptions import GISIndia4LogisticsError, ServiceError


def safe_error_response(error: Exception) -> JSONResponse:
    contract = route_error_contract(error)
    return JSONResponse(status_code=contract["status"], content={"detail": contract})


async def _http_error(request: Request, error: StarletteHTTPException):
    # Unknown paths and methods use the same body shape as domain errors.
    contract = http_error_contract(error.status_code, error.detail)
    return JSONResponse(status_code=error.status_code, content={"detail": contract},
                        headers=getattr(error, "headers", None))


async def _domain_error(request: Request, error: GISIndia4LogisticsError):
    if isinstance(error, ServiceError):  # its message is written for the caller
        contract = http_error_contract(error.status_code, str(error), getattr(error, "candidates", None))
        return JSONResponse(status_code=error.status_code, content={"detail": contract})
    return safe_error_response(error)


async def _tool_input_error(request: Request, error: ToolInputError):
    contract = http_error_contract(422, str(error))
    return JSONResponse(status_code=422, content={"detail": contract})


async def _invalid_request(request: Request, error: Exception):
    # Never echo validation input, errors or local paths.
    return safe_error_response(ValidationError.from_exception_data("Request", []))


async def _unexpected_error(request: Request, error: Exception):
    return safe_error_response(error)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(GISIndia4LogisticsError, _domain_error)
    app.add_exception_handler(ToolInputError, _tool_input_error)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(ValidationError, _invalid_request)
    app.add_exception_handler(Exception, _unexpected_error)
