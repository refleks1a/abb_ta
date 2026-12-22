"""Only a token Firebase issued for this project, still valid, names an account."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from account_support import (
    KEY_ID,
    OPERATOR,
    OTHER_KEY,
    PRIVATE_KEY,
    PROJECT,
    TestKeys,
    account,
    accounts_settings,
    token,
)

from abb_api.config import Settings
from abb_api.headers import content_policy
from abb_api.identity import GoogleKeys, KeysUnavailableError, TokenVerifier, guest_owner
from abb_api.main import create_app

URL = "postgresql+asyncpg://unused/unused"
NOW = int(time.time())


@pytest.fixture
def verifier() -> TokenVerifier:
    return TokenVerifier(PROJECT, TestKeys())


async def test_a_valid_token_names_its_account(verifier: TokenVerifier) -> None:
    assert await verifier.account_id(token("account-a")) == "account-a"


@pytest.mark.parametrize(
    "forged",
    [
        pytest.param(lambda: token(key=OTHER_KEY), id="signed by someone else"),
        pytest.param(lambda: token(kid="unknown"), id="unknown key"),
        pytest.param(lambda: token(exp=NOW - 3600, iat=NOW - 7200), id="expired"),
        pytest.param(lambda: token(aud="another-project"), id="for another project"),
        pytest.param(lambda: token(iss="https://evil.example"), id="another issuer"),
        pytest.param(lambda: token(iat=NOW + 3600), id="issued in the future"),
        pytest.param(lambda: token(auth_time=NOW + 3600), id="signed in in the future"),
        pytest.param(lambda: token(""), id="no account"),
        pytest.param(lambda: token("x" * 129), id="impossible account"),
        pytest.param(lambda: token(exp=None), id="never expires"),
        pytest.param(lambda: "not.a.token", id="garbage"),
        pytest.param(lambda: "", id="empty"),
        pytest.param(
            lambda: jwt.encode({"sub": "a", "aud": PROJECT}, "", algorithm="none"),
            id="unsigned",
        ),
        pytest.param(
            lambda: jwt.encode(
                {"sub": "a", "aud": PROJECT}, "s" * 32, algorithm="HS256", headers={"kid": KEY_ID}
            ),
            id="another algorithm",
        ),
    ],
)
async def test_a_forged_token_names_nobody(
    verifier: TokenVerifier, forged: Callable[[], str]
) -> None:
    assert await verifier.account_id(forged()) is None


def _jwks(calls: list[int], *, fail: bool = False) -> httpx.MockTransport:
    public = jwt.algorithms.RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key(), as_dict=True)

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        if fail:
            return httpx.Response(500)
        key = {**public, "kid": KEY_ID, "alg": "RS256", "use": "sig"}
        return httpx.Response(
            200, json={"keys": [key]}, headers={"cache-control": "public, max-age=600"}
        )

    return httpx.MockTransport(handler)


async def test_googles_keys_are_fetched_once_and_not_for_every_unknown_id() -> None:
    calls: list[int] = []
    verifier = TokenVerifier(PROJECT, GoogleKeys(_jwks(calls)))
    assert await verifier.account_id(token("a")) == "a"
    assert await verifier.account_id(token("b")) == "b"
    for _ in range(5):  # a flood of made-up key IDs must not flood Google
        assert await verifier.account_id(token(kid="made-up")) is None
    assert len(calls) == 1


async def test_unreachable_keys_are_an_outage_not_a_bad_sign_in() -> None:
    with pytest.raises(KeysUnavailableError):
        await GoogleKeys(_jwks([], fail=True)).key(KEY_ID)
    app = create_app(accounts_settings(URL), GoogleKeys(_jwks([], fail=True)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as api:
        assert (await api.get("/api/me", headers=account())).status_code == 503


def test_a_guest_is_stored_as_a_hash_of_a_random_id() -> None:
    guest = str(uuid4())
    owner = guest_owner(guest)
    assert owner is not None
    assert guest not in owner
    assert owner == guest_owner(guest)
    for weak in (None, "", "1", "guest", str(uuid4()).upper(), "0" * 36, f"{guest} "):
        assert guest_owner(weak) is None


async def _me(settings: Settings, headers: dict[str, str]) -> httpx.Response:
    app = create_app(settings, TestKeys())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as api:
        return await api.get("/api/me", headers=headers)


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, {"user_id": None, "operator": False}),
        ({"X-Guest-Id": str(uuid4())}, {"user_id": None, "operator": False}),
        (account("account-a"), {"user_id": "account-a", "operator": False}),
        (account(OPERATOR), {"user_id": OPERATOR, "operator": True}),
    ],
)
async def test_who_the_caller_is(headers: dict[str, str], expected: dict[str, Any]) -> None:
    assert (await _me(accounts_settings(URL), headers)).json() == expected


async def test_a_bad_sign_in_is_refused_not_read_as_a_guest() -> None:
    guest = {"X-Guest-Id": str(uuid4())}
    for value in (f"Bearer {token(key=OTHER_KEY)}", "Bearer ", "Basic abc"):
        response = await _me(accounts_settings(URL), {**guest, "Authorization": value})
        assert response.status_code == 401


async def test_without_accounts_everyone_is_the_operator() -> None:
    response = await _me(Settings(database_url=URL), {})
    assert response.json() == {"user_id": None, "operator": True}


def test_half_a_firebase_config_stops_the_start() -> None:
    with pytest.raises(ValueError, match="all four"):
        Settings(database_url=URL, firebase_project_id="p")
    assert not Settings(database_url=URL, firebase_project_id="").accounts_enabled


async def test_the_page_cannot_be_framed_and_caches_are_told_apart(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>page</title>")
    (tmp_path / "assets" / "index-abc.js").write_text("1")
    app = create_app(Settings(database_url=URL, static_dir=tmp_path))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as api:
        page, asset = await api.get("/"), await api.get("/assets/index-abc.js")
        me, gone = await api.get("/api/me"), await api.get("/assets/index-old.js")
    assert page.headers["cache-control"] == "no-cache"
    assert "immutable" in asset.headers["cache-control"]
    assert (me.headers["cache-control"], gone.headers["cache-control"]) == ("no-store", "no-store")
    for response in (page, asset, me, gone):
        assert response.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"


def test_the_page_may_contact_only_what_it_needs() -> None:
    alone, with_accounts = content_policy(None), content_policy("p.firebaseapp.com")
    assert "script-src 'self';" in alone
    assert "connect-src 'self';" in alone
    assert "frame-src 'none'" in alone
    assert "https://" not in alone
    assert "script-src 'self' https://apis.google.com;" in with_accounts
    assert "frame-src https://p.firebaseapp.com;" in with_accounts
    for policy in (alone, with_accounts):
        scripts = policy.split("script-src")[1].split(";")[0]
        assert "unsafe" not in scripts
