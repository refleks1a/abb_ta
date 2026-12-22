"""Who is calling: a signed-in account, a guest, or, without accounts, anyone.

- A signed-in browser sends its Firebase ID token. It is checked here against Google's public
  keys; only the account ID in it is used, and no email or name is stored.
- A guest's browser sends an ID it made up, 122 random bits, which works like a password for
  that guest's conversations. Only its hash is stored, so the database does not give access.
- Without a Firebase project in the settings there are no accounts, as in a local run, and
  everything is open.
"""

import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status

from abb_api.config import Settings
from abb_api.models import Conversation

log = logging.getLogger(__name__)

GOOGLE_KEYS_URL = (
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
)
GUEST_HEADER = "x-guest-id"
_GUEST_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"  # a random UUID
)
LEEWAY_SECONDS = 30
MIN_REFRESH_SECONDS = 60  # an unknown key ID may not trigger more than one fetch a minute


class KeysUnavailableError(Exception):
    """Google's public keys could not be fetched, so no token can be checked."""


class KeySource(Protocol):
    async def key(self, key_id: str) -> Any | None:
        """The public key with this ID, or None when there is none."""
        ...


class GoogleKeys:
    """Google's token-signing keys, kept for as long as their response allows."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._keys: dict[str, Any] = {}
        self._expires = 0.0
        self._fetched = -float(MIN_REFRESH_SECONDS)
        self._lock = asyncio.Lock()

    async def key(self, key_id: str) -> Any | None:
        if self._stale(key_id):
            async with self._lock:
                if self._stale(key_id):  # another request may have fetched them meanwhile
                    await self._fetch()
        return self._keys.get(key_id)

    def _stale(self, key_id: str) -> bool:
        now = time.monotonic()
        rotated = key_id not in self._keys and now - self._fetched >= MIN_REFRESH_SECONDS
        return now >= self._expires or rotated

    async def _fetch(self) -> None:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=5) as http:
                response = await http.get(GOOGLE_KEYS_URL)
                response.raise_for_status()
            keys = {key["kid"]: jwt.PyJWK(key).key for key in response.json()["keys"]}
        except (httpx.HTTPError, ValueError, KeyError, jwt.PyJWTError) as exc:
            log.warning("could not fetch Google's signing keys: %s", type(exc).__name__)
            raise KeysUnavailableError from exc
        max_age = re.search(r"max-age=(\d+)", response.headers.get("cache-control", ""))
        self._fetched = time.monotonic()
        self._expires = self._fetched + (int(max_age.group(1)) if max_age else 3600)
        self._keys = keys


class TokenVerifier:
    """Checks a Firebase ID token as Firebase documents it: signature, project, issuer,
    lifetime and subject."""

    def __init__(self, project_id: str, keys: KeySource) -> None:
        self.project_id = project_id
        self.keys = keys

    async def account_id(self, token: str) -> str | None:
        """The account the token was issued to, or None when the token is not valid."""
        try:
            key_id = jwt.get_unverified_header(token).get("kid")
            key = await self.keys.key(key_id) if isinstance(key_id, str) else None
            if key is None:
                return None
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.project_id,
                issuer=f"https://securetoken.google.com/{self.project_id}",
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except jwt.PyJWTError:
            return None
        account = claims["sub"]
        signed_in_at = claims.get("auth_time", 0)
        if not isinstance(account, str) or not 0 < len(account) <= 128:
            return None
        if not isinstance(signed_in_at, int) or signed_in_at > time.time() + LEEWAY_SECONDS:
            return None
        return account


@dataclass(frozen=True)
class Identity:
    """`owner` is what the caller's conversations are stored under: "user:<account ID>" or
    "guest:<hash>". `open` means the app runs without accounts."""

    owner: str | None
    user_id: str | None = None
    operator: bool = False
    open: bool = False

    def may_use(self, conversation: Conversation) -> bool:
        """Only the owner, not even an operator, continues a conversation or lists it."""
        return self.open or (self.owner is not None and conversation.owner == self.owner)


def guest_owner(guest_id: str | None) -> str | None:
    """How a guest is stored, or None when the ID is not one a browser would make."""
    if guest_id is None or not _GUEST_ID.fullmatch(guest_id):
        return None
    return f"guest:{hashlib.sha256(guest_id.encode()).hexdigest()}"


async def identify(request: Request) -> Identity:
    """The caller. A token that is not valid is refused rather than read as a guest, so an
    expired session never writes to the wrong owner."""
    settings: Settings = request.app.state.settings
    verifier: TokenVerifier | None = request.app.state.token_verifier
    guest = guest_owner(request.headers.get(GUEST_HEADER))
    if verifier is None:
        return Identity(owner=guest, operator=True, open=True)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if not scheme:
        return Identity(owner=guest)
    try:
        account = await verifier.account_id(token) if scheme.lower() == "bearer" else None
    except KeysUnavailableError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in cannot be checked right now."
        ) from exc
    if account is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Your sign-in has expired. Sign in again."
        )
    return Identity(
        owner=f"user:{account}", user_id=account, operator=account in settings.operators
    )


IdentityDep = Annotated[Identity, Depends(identify)]


async def require_operator(identity: IdentityDep) -> Identity:
    if identity.operator:
        return identity
    if identity.user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in as an operator to see this.")
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an operator can see this.")


OperatorDep = Annotated[Identity, Depends(require_operator)]
