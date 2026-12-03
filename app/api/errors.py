"""ApiError and the handlers that give every error one shape:

    {"error": {"code": "...", "message": "..."}}

This covers FastAPI's own 404/405/422 and unexpected 500s, which never leak internals.
"""

from __future__ import annotations

import logging
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("agentack.api")

_CODES = {
    400: "bad_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "unavailable",
}


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
        docs: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers
        # A page that explains the rule (trial upload rules); added to the error JSON.
        self.docs = docs


def error_response(
    status_code: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
    docs: str | None = None,
) -> JSONResponse:
    error = {"code": code, "message": message}
    if docs:
        error["docs"] = docs
    # Never cached: Cloudflare caches 404s for static-looking paths (.svg, .png…) when the
    # origin says nothing, so a file asked for during a deploy stayed "not found" for hours.
    headers = {"Cache-Control": "no-store", **(headers or {})}
    return JSONResponse({"error": error}, status_code=status_code, headers=headers)


def site_not_found() -> ApiError:
    """The one 404 for a missing site, another key's site, and any id the router can't
    match (e.g. one containing '/'): byte-identical to the routing 404."""
    return ApiError(404, "not_found", _phrase(404))


def unauthorized(message: str) -> ApiError:
    return ApiError(401, "unauthorized", message, headers={"WWW-Authenticate": "Bearer"})


KEY_EXPIRED_MESSAGE = "Trial key expired. Create a new one or keep your site (coming soon)."


def key_expired() -> ApiError:
    """A trial key past its expires_at. Its own code, so clients can offer a new key."""
    return ApiError(401, "key_expired", KEY_EXPIRED_MESSAGE, headers={"WWW-Authenticate": "Bearer"})


def name_invalid() -> ApiError:
    """A requested site name that breaks the format rules. The message is the rules."""
    from app.names import NAME_RULES

    return ApiError(400, "name_invalid", NAME_RULES[0].upper() + NAME_RULES[1:])


def name_unavailable() -> ApiError:
    """One answer for a name that is taken, reserved, filtered or recently released, so the
    API can't be used to learn which (or which words the filter holds)."""
    return ApiError(
        409,
        "name_unavailable",
        "That site name is not available. Choose another; GET /v1/names/{name} checks one and suggests another.",
    )


def name_not_allowed() -> ApiError:
    """A free trial key asked for a name: trial sites always get a random one."""
    return ApiError(403, "name_not_allowed", "Free trial keys can't choose a site name; trial sites get a random one.")


def _phrase(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase.lower()
    except ValueError:
        return "error"


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.headers, exc.docs)


# Paths that are always the API: their misses answer JSON even to a browser.
_API_PREFIXES = ("/v1/", "/auth/")


def _wants_page(request: Request) -> bool:
    """A person's browser asking for a page that doesn't exist: GET or HEAD, an Accept that
    names text/html (browsers send it for every page; API clients and curl don't), and not
    an API path. Everyone else keeps the JSON error."""
    path = request.url.path
    return (
        request.method in ("GET", "HEAD")
        and "text/html" in request.headers.get("accept", "")
        and not path.startswith(_API_PREFIXES)
        and getattr(request.app.state, "not_found_page", None) is not None
    )


def _not_found_page(request: Request) -> Response:
    from app.api.pages import HTML, PAGE_HEADERS  # here: app.api.pages imports this module's users

    body: bytes = request.app.state.not_found_page
    headers = {**PAGE_HEADERS, "Content-Length": str(len(body))}
    return Response(b"" if request.method == "HEAD" else body, status_code=404, media_type=HTML, headers=headers)


async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    # Routing errors (unknown route, wrong method). The detail is never echoed.
    if exc.status_code == 404 and _wants_page(request):
        return _not_found_page(request)
    code = _CODES.get(exc.status_code, "error")
    return error_response(exc.status_code, code, _phrase(exc.status_code), exc.headers)


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    message = "invalid request"
    if errors:
        loc = ".".join(str(part) for part in errors[0].get("loc", ()))
        message = f"{loc}: {errors[0].get('msg', 'invalid')}" if loc else message
    return error_response(422, "validation_error", message)


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return error_response(500, "internal_error", "internal server error")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled)
