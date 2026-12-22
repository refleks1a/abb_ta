"""Response headers for the browser: protection for the page, and how long to keep what."""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECURITY = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


def content_policy(auth_domain: str | None) -> str:
    """What the page may load and contact: its own files and API, and with accounts, what
    Firebase sign-in needs. Script that got into an answer or a passage would not run, and
    could send nothing anywhere. No other site may show the page in a frame, where a click
    could be stolen. The charts set styles on elements, which needs 'unsafe-inline'."""
    scripts, contacts, frames = ["'self'"], ["'self'"], []
    if auth_domain:
        scripts.append("https://apis.google.com")
        contacts += ["https://identitytoolkit.googleapis.com", "https://securetoken.googleapis.com"]
        frames.append(f"https://{auth_domain}")
    rules = {
        "default-src": ["'self'"],
        "script-src": scripts,
        "style-src": ["'self'", "'unsafe-inline'"],
        "img-src": ["'self'", "data:"],
        "connect-src": contacts,
        "frame-src": frames or ["'none'"],
        "object-src": ["'none'"],
        "base-uri": ["'none'"],
        "form-action": ["'self'"],
        "frame-ancestors": ["'none'"],
    }
    return "; ".join(f"{name} {' '.join(allowed)}" for name, allowed in rules.items())


# FastAPI's own pages about the API load their viewer from a public CDN.
API_PAGES = frozenset({"/docs", "/redoc"})


def cache_rule(path: str) -> str:
    """Built files carry a hash in their name and never change. The page itself is checked
    each time, so a new release does not ask for files that are gone. Answers about a person
    are not kept at all."""
    if path.startswith("/assets/"):
        return "public, max-age=31536000, immutable"
    return "no-store" if path.startswith("/api/") else "no-cache"


class BrowserHeaders:
    """Plain ASGI, so a streamed answer passes through untouched."""

    def __init__(self, app: ASGIApp, auth_domain: str | None = None) -> None:
        self.app = app
        self.policy = content_policy(auth_domain)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY.items():
                    headers.setdefault(name, value)
                headers.setdefault(
                    "Content-Security-Policy",
                    "frame-ancestors 'none'" if scope["path"] in API_PAGES else self.policy,
                )
                if message["status"] < 400:
                    headers.setdefault("Cache-Control", cache_rule(scope["path"]))
                else:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, with_headers)
