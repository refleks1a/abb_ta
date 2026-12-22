"""Firebase-like tokens signed with a key made here, instead of Google's."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from abb_api.config import Settings

PROJECT = "abb-test"
KEY_ID = "test-key"
PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OPERATOR = "operator-account"


class TestKeys:
    __test__ = False

    async def key(self, key_id: str) -> Any | None:
        return PRIVATE_KEY.public_key() if key_id == KEY_ID else None


def token(
    account: str = "account-a", *, key: Any = PRIVATE_KEY, kid: str = KEY_ID, **claims: Any
) -> str:
    now = int(time.time())
    payload = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": account,
        "iat": now - 10,
        "auth_time": now - 10,
        "exp": now + 3600,
        "email": "never-stored@example.com",
        **claims,
    }
    payload = {name: value for name, value in payload.items() if value is not None}
    return jwt.encode(payload, key, algorithm="RS256", headers={"kid": kid})


def account(name: str = "account-a") -> dict[str, str]:
    return {"Authorization": f"Bearer {token(name)}"}


def accounts_settings(database_url: str, **extra: Any) -> Settings:
    return Settings(
        database_url=database_url,
        firebase_project_id=PROJECT,
        firebase_api_key="public-key",
        firebase_auth_domain="abb-test.firebaseapp.com",
        firebase_app_id="1:1:web:1",
        operator_ids=f" {OPERATOR}, someone-else",
        **extra,
    )
