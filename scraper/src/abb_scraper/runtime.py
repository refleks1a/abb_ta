"""Fetch the data abb-bank.az loads in the browser after the page arrives.

Branch and ATM lists, cashback categories, Faydalı Club partners, calculator rates, currency
rates, and the awards list are not in any page's HTML or RSC payload. The page's CMS entry
holds only a placeholder component (`ui-sections.cashback-categories`), and the browser fills
it from one of two places:

- **Next.js server actions**: a POST to any page with a `Next-Action` header naming the
  action. Action ids change with every deployment, so they are read from the site's
  JavaScript, where each is declared next to its function name. The language comes from the
  path the action is posted to (`/`, `/en`, `/ru`).
- **The site's JSON gateway** (`/web-api/...`), whose language comes from `Accept-Language`.

Both are what the site's own pages call. Responses are kept per (source, language) for the
page extractor and the service-point mapper.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from urllib.parse import urljoin

import httpx

from abb_contracts.export import UrlOutcome, UrlReport
from abb_scraper.flight import parse_rows, resolve

ACTION_DECLARATION = re.compile(
    r'createServerReference\)?\(\s*"([0-9a-f]{40,64})"[^)]*?"([A-Za-z_$][\w$]*)"\s*\)'
)
SCRIPT_SRC = re.compile(r'<script[^>]+src="(/_next/static/chunks/[^"]+\.js)"')
LANGUAGE_PATHS = {"az": "/", "en": "/en", "ru": "/ru"}
ALL_PARTNERS = "A15Plf6lPXE3WIFBtiAbm"  # the "Hamısı" (all) Faydalı Club category

Call = Callable[[], Awaitable[Any]]
Fetch = Callable[[str, str, Call], Awaitable[Any]]
"""Fetch one source: (source name, report label, request) -> value, or None on failure."""


@dataclass(frozen=True)
class Source:
    """One runtime data source: a server action or a gateway path."""

    name: str
    action: str | None = None
    gateway: str | None = None


SOURCES: tuple[Source, ...] = (
    Source("branches", action="getBranches"),
    Source("branch_filters", action="getBranchFilters"),
    Source("departments", action="getSubBranches"),
    Source("abroad_offices", action="getAbroadOffices"),
    Source("atms", gateway="service-network/atm"),
    Source("payment_terminals", gateway="service-network/terminal"),
    Source("awards", action="getAwards"),
    Source("top_awards", action="getTopAwards"),
    Source("currency", action="getCurrency"),
    Source("deposit_calculator", action="getDepositCalculator"),
    Source("loan_calculator", action="getLoanCalculator"),
    Source("car_loan_calculator", action="getCarLoanCalculator"),
    Source("mortgage_calculator", action="getMortgageCalculator"),
    Source("ainur", action="getAinurLandingPage"),
    Source("cashback_categories", gateway="cashback-categories"),
    Source("fayda_max_tiers", gateway="fayda-max-tiers"),
    Source("fayda_max_faq", gateway="fayda-max-faq"),
    Source("club_categories", gateway="faydali-club/categories"),
)


class RuntimeSourceError(Exception):
    """A runtime source answered, but not with usable data."""


@dataclass
class RuntimeData:
    """Runtime source values by (source name, language). Missing means the fetch failed."""

    values: dict[tuple[str, str], Any] = field(default_factory=dict)

    def get(self, name: str, language: str) -> Any:
        return self.values.get((name, language))


def discover_actions(scripts: list[str]) -> dict[str, str]:
    """Server-action ids by function name, from the site's JavaScript chunks."""
    actions: dict[str, str] = {}
    for script in scripts:
        for action_id, name in ACTION_DECLARATION.findall(script):
            actions.setdefault(name, action_id)
    return actions


def action_value(payload: bytes) -> Any:
    """The return value in a server-action response (an RSC flight stream).

    Row 0 is `{"a": "$@1", ...}`: the answer is the row it references, with any further row
    references resolved.
    """
    rows = parse_rows(payload)
    head = rows.get("0")
    pointer = head.get("a") if isinstance(head, dict) else None
    if not isinstance(pointer, str) or not pointer.startswith("$@"):
        raise RuntimeSourceError("response has no action result row")
    return resolve(rows.get(pointer[2:]), rows)


async def fetch_runtime(
    client: httpx.AsyncClient,
    base_url: str,
    languages: frozenset[str],
    delay_seconds: float,
    log: Callable[[str], None],
) -> tuple[RuntimeData, list[UrlReport]]:
    """Fetch every runtime source in every language. One report entry per request."""
    data = RuntimeData()
    reports: list[UrlReport] = []
    home = urljoin(base_url, "/")
    try:
        actions = await _actions(client, home)
    except (httpx.HTTPError, RuntimeSourceError) as exc:
        actions = {}
        reports.append(_failed(home + " [server action ids]", exc))
    order = [lang for lang in ("az", "en", "ru") if lang in languages]

    async def get(name: str, url: str, call: Call) -> Any:
        try:
            value = await call()
        except (httpx.HTTPError, RuntimeSourceError, ValueError) as exc:
            reports.append(_failed(url, exc))
            return None
        finally:
            await asyncio.sleep(delay_seconds)
        reports.append(UrlReport(url=url, outcome=UrlOutcome.EXTRACTED, reason=f"runtime {name}"))
        return value

    for language in order:
        for source in SOURCES:
            if source.action:
                if source.action not in actions:
                    reports.append(
                        UrlReport(
                            url=_action_label(base_url, language, source.action),
                            outcome=UrlOutcome.FAILED,
                            reason="server action not found in site scripts",
                        )
                    )
                    continue
                action_id = actions[source.action]
                value = await get(
                    source.name,
                    _action_label(base_url, language, source.action),
                    partial(_call_action, client, base_url, action_id, language),
                )
            else:
                path = str(source.gateway)
                value = await get(
                    source.name,
                    f"{urljoin(base_url, '/web-api/' + path)} [{language}]",
                    partial(_gateway, client, base_url, path, language),
                )
            if value is not None:
                data.values[(source.name, language)] = value

        data.values.update(await _branch_features(client, base_url, actions, language, data, get))
        partners = await _club_partners(client, base_url, language, data, get)
        if partners is not None:
            data.values[("club_partners", language)] = partners
    log(
        f"runtime sources: {sum(1 for r in reports if r.outcome is UrlOutcome.EXTRACTED)} "
        f"fetched, {sum(1 for r in reports if r.outcome is UrlOutcome.FAILED)} failed"
    )
    return data, reports


async def _branch_features(
    client: httpx.AsyncClient,
    base_url: str,
    actions: dict[str, str],
    language: str,
    data: RuntimeData,
    get: Fetch,
) -> dict[tuple[str, str], Any]:
    """Branch filter memberships ("open on weekends", "safe box"), by branch documentId.

    `getBranches(key)` returns the branches in one filter; the site shows filter titles as
    chips, so membership becomes a feature labelled with the filter's own title.
    """
    filters = data.get("branch_filters", language)
    items = filters.get("data") if isinstance(filters, dict) else None
    if not isinstance(items, list) or "getBranches" not in actions:
        return {}
    members: dict[str, list[str]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key, title = item.get("key"), item.get("title")
        if not isinstance(key, str) or not isinstance(title, str):
            continue
        branches = await get(
            "branches",
            _action_label(base_url, language, f"getBranches({key})"),
            partial(_call_action, client, base_url, actions["getBranches"], language, [key]),
        )
        for branch in branches if isinstance(branches, list) else []:
            document_id = branch.get("documentId") if isinstance(branch, dict) else None
            if isinstance(document_id, str):
                members.setdefault(document_id, []).append(title.strip())
    return {("branch_features", language): members}


async def _club_partners(
    client: httpx.AsyncClient,
    base_url: str,
    language: str,
    data: RuntimeData,
    get: Fetch,
) -> list[dict[str, Any]] | None:
    """Every Faydalı Club partner, with the names of the categories (malls) it belongs to."""
    categories = data.get("club_categories", language)
    if not isinstance(categories, list):
        return None
    partners: dict[str, dict[str, Any]] = {}
    for category in categories:
        if not isinstance(category, dict):
            continue
        category_id, category_name = category.get("id"), category.get("name")
        if not isinstance(category_id, str):
            continue
        page, pages = 0, 1
        while page < pages:
            url = f"{urljoin(base_url, '/web-api/faydali-club/partners/' + category_id)}"
            result = await get(
                "club_partners",
                f"{url}?page={page} [{language}]",
                partial(_json, client, url, language, {"page": page}),
            )
            if not isinstance(result, dict):
                break
            total, content = result.get("totalPages"), result.get("content")
            pages = total if isinstance(total, int) else 0
            for partner in content if isinstance(content, list) else []:
                partner_id = partner.get("id") if isinstance(partner, dict) else None
                if not isinstance(partner_id, str):
                    continue
                entry = partners.setdefault(partner_id, {**partner, "categories": []})
                if category_id != ALL_PARTNERS and isinstance(category_name, str):
                    entry["categories"].append(category_name)
            page += 1
    return list(partners.values())


async def _actions(client: httpx.AsyncClient, home: str) -> dict[str, str]:
    response = await client.get(home)
    response.raise_for_status()
    scripts = []
    for src in dict.fromkeys(SCRIPT_SRC.findall(response.text)):
        chunk = await client.get(urljoin(home, src))
        if chunk.status_code == 200:
            scripts.append(chunk.text)
    actions = discover_actions(scripts)
    if not actions:
        raise RuntimeSourceError("no server actions declared in the home page's scripts")
    return actions


async def _call_action(
    client: httpx.AsyncClient,
    base_url: str,
    action_id: str,
    language: str,
    args: list[Any] | None = None,
) -> Any:
    response = await client.post(
        urljoin(base_url, LANGUAGE_PATHS[language]),
        headers={
            "Next-Action": action_id,
            "Accept": "text/x-component",
            "Content-Type": "text/plain;charset=UTF-8",
        },
        content=json.dumps(args or []),
    )
    response.raise_for_status()
    if "text/x-component" not in response.headers.get("content-type", ""):
        raise RuntimeSourceError(f"unexpected content type {response.headers.get('content-type')}")
    value = action_value(response.content)
    if value is None:
        raise RuntimeSourceError("action returned no data")
    return value


async def _gateway(client: httpx.AsyncClient, base_url: str, path: str, language: str) -> Any:
    body = await _json(client, urljoin(base_url, "/web-api/" + path), language)
    # Service-network endpoints wrap results as {"data": [...], "message": ...}.
    if isinstance(body, dict) and set(body) == {"data", "message"}:
        return body["data"]
    return body


async def _json(
    client: httpx.AsyncClient, url: str, language: str, params: dict[str, Any] | None = None
) -> Any:
    response = await client.get(
        url, params=params, headers={"Accept": "application/json", "Accept-Language": language}
    )
    response.raise_for_status()
    return response.json()


def _action_label(base_url: str, language: str, action: str) -> str:
    return f"{urljoin(base_url, LANGUAGE_PATHS[language])} [server action {action}]"


def _failed(url: str, exc: Exception) -> UrlReport:
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
    return UrlReport(
        url=url,
        outcome=UrlOutcome.FAILED,
        http_status=status,
        reason=f"HTTP {status}" if status else "runtime source error",
        detail=f"{type(exc).__name__}: {exc}"[:300],
    )
