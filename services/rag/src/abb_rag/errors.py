"""Requests that need the database while it cannot be reached get a 503 with a reason."""

import logging
import socket

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

log = logging.getLogger(__name__)

DATABASE_UNAVAILABLE = "The database is unavailable."
# Raised while connecting, on a lost connection or when all are busy; SQL errors stay 500s.
UNREACHABLE: tuple[type[Exception], ...] = (
    OperationalError,
    InterfaceError,
    ConnectionError,
    socket.gaierror,
    TimeoutError,
    PoolTimeoutError,  # no connection became free in time
)


def handle_database_outages(app: FastAPI) -> None:
    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        log.warning(
            "database unavailable",
            extra={"fields": {"path": request.url.path, "error_type": type(exc).__name__}},
        )
        return JSONResponse(
            {"detail": DATABASE_UNAVAILABLE}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE
        )

    for error in UNREACHABLE:
        app.add_exception_handler(error, unavailable)
