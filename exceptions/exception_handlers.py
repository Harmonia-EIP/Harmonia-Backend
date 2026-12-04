"""Toutes les erreurs de l'API ont le même format :

    {"error_code": "<ErrorCode>", "detail": "<message lisible>"}

- AppException (nos exceptions métier) : son code et son message ;
- validation des requêtes : VALIDATION_ERROR (ou INVALID_EMAIL) ;
- route inconnue / mauvaise méthode : NOT_FOUND / METHOD_NOT_ALLOWED ;
- conflit d'unicité en base non anticipé : CONFLICT (409) ;
- toute autre erreur : INTERNAL_ERROR (500), détail réel seulement dans les logs.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .custom_exceptions import AppException, ErrorCode

logger = logging.getLogger(__name__)

_HTTP_CODES = {
    404: (ErrorCode.NOT_FOUND, "Resource not found."),
    405: (ErrorCode.METHOD_NOT_ALLOWED, "Method not allowed."),
}


def error_response(
    status_code: int,
    code: ErrorCode,
    detail: str,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error_code": code.value, "detail": detail},
        headers=headers,
    )


async def app_exception_handler(request: Request, exc: AppException):
    return error_response(
        exc.status_code, exc.error_code, exc.detail, getattr(exc, "headers", None)
    )


async def request_validation_exception_handler(
    request: Request, exc: RequestValidationError
):
    error = exc.errors()[0]
    loc = [str(part) for part in error.get("loc", ())]
    msg = str(error.get("msg", "Invalid value"))
    # "Value error, Provide at least one field" -> "Provide at least one field"
    msg = msg.removeprefix("Value error, ")
    field = loc[-1] if loc else ""

    # Email invalide -> code dédié
    if field in ("email", "new_email") and "email address" in msg:
        return error_response(400, ErrorCode.INVALID_EMAIL, "Invalid email.")

    # Erreur sur le corps entier (validateur de modèle, JSON invalide)
    if len(loc) <= 1:
        detail = f"Invalid request: {msg}"
    else:
        detail = f"Invalid value for '{field}': {msg}"
    return error_response(422, ErrorCode.VALIDATION_ERROR, detail)


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    """Erreurs HTTP produites par le framework lui-même (route inconnue,
    méthode non autorisée...)."""
    code, default = _HTTP_CODES.get(exc.status_code, (ErrorCode.HTTP_ERROR, None))
    detail = default or (exc.detail if isinstance(exc.detail, str) else "HTTP error.")
    return error_response(exc.status_code, code, detail, getattr(exc, "headers", None))


async def integrity_error_handler(request: Request, exc: IntegrityError):
    """Contrainte d'unicité ou de clé violée sans être anticipée par un
    service (ex. deux requêtes simultanées) : 409 plutôt que 500."""
    logger.warning(
        "Integrity error on %s %s: %s", request.method, request.url.path, exc
    )
    return error_response(
        409, ErrorCode.CONFLICT, "This action conflicts with existing data."
    )


async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return error_response(500, ErrorCode.INTERNAL_ERROR, "Internal server error.")


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppException, app_exception_handler)
    app.add_exception_handler(
        RequestValidationError, request_validation_exception_handler
    )
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
