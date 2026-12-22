"""Usage limits, so that nobody can run up the OpenAI bill of a public app.

Three counts, each for a UTC day or hour: by network address, by person (account or guest),
and for everyone together. The address matters because a guest gets a new ID by clearing the
browser's storage; the total, because addresses are cheap too. A limit that is not set does
not apply, and none is set by default. Operators are counted but never refused.

Counts are kept in the database, so they hold across restarts and instances. An address is
stored only as a keyed hash, and rows are deleted after two days.
"""

import hashlib
import hmac
import ipaddress
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_api.config import Settings
from abb_api.identity import Identity, IdentityDep
from abb_api.models import Usage
from abb_api.telemetry import LIMITED

log = logging.getLogger(__name__)

KEEP = timedelta(days=2)

type Kind = Literal["question", "file"]


@dataclass(frozen=True)
class Limit:
    name: str  # for the metrics: "address", "person" or "total"
    key: str
    window: timedelta
    most: int
    refusal: str


def client_address(request: Request, proxies: int) -> str:
    """The caller's network address. Each trusted proxy appends the address it saw to
    X-Forwarded-For, so with `proxies` of them it is that many from the end; anything before
    was written by the caller and proves nothing. An IPv6 network counts as one address, as
    one customer usually holds all of it."""
    address = request.client.host if request.client else ""
    if proxies:
        chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",")]
        address = chain[-proxies] if len(chain) >= proxies and chain[-proxies] else address
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return "unknown"
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


def _hashed(settings: Settings, address: str) -> str:
    """Keyed, as all of IPv4 could be tried against a plain hash. The key is derived from
    the database password, which is not in the database."""
    key = hashlib.sha256(settings.database_url.encode()).digest()
    return hmac.new(key, address.encode(), hashlib.sha256).hexdigest()[:32]


def limits_for(settings: Settings, kind: Kind, identity: Identity, address: str) -> list[Limit]:
    """The limits that are set, in the order they are counted."""
    hour, day = timedelta(hours=1), timedelta(days=1)
    place = f"{kind}:address:{_hashed(settings, address)}"
    if kind == "file":
        wanted: list[tuple[str, str | None, timedelta, int | None, str]] = [
            ("address", place, hour, settings.files_per_hour_address, "files from your network")
        ]
    else:
        person = f"question:person:{identity.owner}" if identity.owner else None
        wanted = [
            (
                "address",
                place,
                hour,
                settings.questions_per_hour_address,
                "questions from your network",
            ),
            ("person", person, day, settings.questions_per_day_person, "questions from you"),
            ("total", "question:total", day, settings.questions_per_day_total, "questions"),
        ]
    return [
        Limit(name, key, window, most, _refusal(what, window))
        for name, key, window, most, what in wanted
        if most is not None and key is not None
    ]


def _refusal(what: str, window: timedelta) -> str:
    again = "in an hour" if window <= timedelta(hours=1) else "tomorrow"
    return f"Too many {what} for now. Please try again {again}."


async def spend(session: AsyncSession, limits: list[Limit], *, enforce: bool) -> Limit | None:
    """Count one use against every limit, all or none. Returns the limit that is used up."""
    now = datetime.now(UTC)
    for limit in limits:
        started = _window_start(now, limit.window)
        counted = insert(Usage).values(key=limit.key, window_start=started, count=1)
        counted = counted.on_conflict_do_update(
            index_elements=[Usage.key, Usage.window_start],
            set_={"count": Usage.count + 1},
            where=(Usage.count < limit.most) if enforce else None,
        )
        if await session.scalar(counted.returning(Usage.count)) is None:
            await session.rollback()  # a refused question does not use up the other limits
            return limit
    await session.commit()
    return None


def _window_start(now: datetime, window: timedelta) -> datetime:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return now - (now - epoch) % window


async def forget_old(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as session, session.begin():
        await session.execute(delete(Usage).where(Usage.window_start < datetime.now(UTC) - KEEP))


def _limited(kind: Kind) -> Callable[[Request, IdentityDep], Awaitable[None]]:
    async def check(request: Request, identity: IdentityDep) -> None:
        settings: Settings = request.app.state.settings
        limits = limits_for(
            settings, kind, identity, client_address(request, settings.trusted_proxies)
        )
        if not limits:
            return
        enforce = identity.open or not identity.operator
        # Its own session: the count must stand whatever becomes of the request.
        async with request.app.state.sessionmaker() as session:
            used_up = await spend(session, limits, enforce=enforce)
        if used_up is None:
            return
        LIMITED.labels(used_up.name).inc()
        log.warning("usage limit reached", extra={"fields": {"limit": used_up.name, "kind": kind}})
        after = datetime.now(UTC)
        wait = _window_start(after, used_up.window) + used_up.window - after
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            used_up.refusal,
            headers={"Retry-After": str(int(wait.total_seconds()) + 1)},
        )

    return check


QuestionLimit = Annotated[None, Depends(_limited("question"))]
FileLimit = Annotated[None, Depends(_limited("file"))]
