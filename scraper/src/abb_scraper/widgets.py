"""Render runtime data where the page shows it.

A page's CMS entry holds placeholders such as `ui-sections.cashback-categories` or
`tabs.deposit-calculator`; the browser fills them from runtime sources (runtime.py). The
extractor asks `Widgets.render` for each component: a list of blocks (possibly empty) means
"this component is a widget, here is its content"; a dict is CMS-shaped data for the
extractor to walk; None means "not a widget".

Values are copied as the site serves them. Table captions and column labels follow the
widget's visible UI: Azerbaijani, English, and Russian currency labels and the Azerbaijani
calculator labels were read from the live pages; English and Russian calculator labels are
plain translations of those (the numbers are untouched).
"""

from collections.abc import Callable
from datetime import date
from typing import Any

from abb_contracts.export import (
    Block,
    FaqBlock,
    HeadingBlock,
    ListBlock,
    TableBlock,
    Term,
    TermsBlock,
)
from abb_scraper.cms import blocks_to_text
from abb_scraper.runtime import RuntimeData
from abb_scraper.text import LinkCollector, clean, rich_text_blocks

# Rate types in the order of the currency page's tabs, mapped by matching tab values.
CURRENCY_TABS = ("CASH", "IB_RATE", "IPS_RATE", "NON-CASH", "STANDARD", "TIER0")
LABELS: dict[str, dict[str, Any]] = {
    "az": {
        "currency_tabs": ["Nağd", "İnternet Bank", "Pərakəndə rəqəmsal əməliyyatlar",
                          "Nağdsız", "AMB", "Plastik kartlar"],
        "currency": "Valyuta", "buy": "Alış", "sell": "Satış", "updated": "Son yenilənmə",
        "amount": "Kredit məbləği", "deposit_amount": "Məbləğ", "term": "Müddət",
        "loan_term": "Kredit müddəti", "rate": "Faiz dərəcəsi",
        "annual_rate": "İllik faiz dərəcəsi",
        "payout": "Faizin ödənilməsi", "every_month": "Hər ay", "every_year": "Hər il",
        "months": "ay", "years": "il", "car_price": "Avtomobilin qiyməti",
        "down_payment": "İlkin ödəniş faizi", "min_down_payment": "Minimum ilkin ödəniş",
        "car_types": {"electric": "Elektrik", "hybrid": "Hibrid", "traditional": "Digər"},
        "term_bands": {"under_13": "13 aydan az", "between_13_and_37": "13–37 ay",
                       "over_37": "37 aydan çox"},
        "deposit_rates": "Depozit faiz dərəcələri, %", "car_rates": "İllik faiz dərəcəsi, %",
    },
    "en": {
        "currency_tabs": ["Cash", "Internet Banking", "Retail digital transactions",
                          "Non-Cash", "CBAR", "Plastic cards"],
        "currency": "Currency", "buy": "Buy", "sell": "Sell", "updated": "Last updated",
        "amount": "Loan amount", "deposit_amount": "Amount", "term": "Term",
        "loan_term": "Loan term", "rate": "Interest rate", "annual_rate": "Annual interest rate",
        "payout": "Interest paid", "every_month": "Monthly", "every_year": "Yearly",
        "months": "months", "years": "years", "car_price": "Car price",
        "down_payment": "Down payment", "min_down_payment": "Minimum down payment",
        "car_types": {"electric": "Electric", "hybrid": "Hybrid", "traditional": "Other"},
        "term_bands": {"under_13": "under 13 months", "between_13_and_37": "13–37 months",
                       "over_37": "over 37 months"},
        "deposit_rates": "Deposit interest rates, %", "car_rates": "Annual interest rate, %",
    },
    "ru": {
        "currency_tabs": ["Наличный", "Интернет Банкинг", "Розничные цифровые транзакции",
                          "Безналичный", "ЦБА", "Пластиковые карты"],
        "currency": "Валюта", "buy": "Покупка", "sell": "Продажа",
        "updated": "Последнее обновление",
        "amount": "Сумма кредита", "deposit_amount": "Сумма", "term": "Срок",
        "loan_term": "Срок кредита", "rate": "Процентная ставка",
        "annual_rate": "Годовая процентная ставка", "payout": "Выплата процентов",
        "every_month": "Ежемесячно", "every_year": "Ежегодно", "months": "мес.",
        "years": "лет", "car_price": "Стоимость автомобиля",
        "down_payment": "Первоначальный взнос", "min_down_payment": "Минимальный взнос",
        "car_types": {"electric": "Электромобиль", "hybrid": "Гибрид", "traditional": "Другой"},
        "term_bands": {"under_13": "менее 13 мес.", "between_13_and_37": "13–37 мес.",
                       "over_37": "более 37 мес."},
        "deposit_rates": "Ставки по депозитам, %", "car_rates": "Годовая процентная ставка, %",
    },
}  # fmt: skip

# Components the browser fills with data exported elsewhere or shown on another page.
SILENT = frozenset(
    {
        "full-page.service-network",  # exported as service points
        "ui-sections.currency",  # home-page teaser of the currency page's tables
        "ui-sections.currency-calculator",  # a converter over the same rates
        # Lists and teasers of pages that the sitemap crawl extracts one by one.
        "ui-sections.relevant-now",
        "ui-sections.news-list",
        "ui-sections.campaign-list",
        "ui-sections.campaigns",
        "ui-sections.press-release",
        "ui-sections.press-release-list",
        "ui-sections.activities-and-projects",
        # Procurement listings: tender notices are out of crawl scope.
        "ui-sections.announcement-of-competitions",
        "ui-sections.subsidiary-announcement-of-competitions",
        "ui-sections.procurement-notifications",
        "ui-sections.procurement-plan",
        "ui-sections.register-of-signed-contracts",
    }
)


class Widgets:
    def __init__(self, runtime: RuntimeData, language: str, links: LinkCollector) -> None:
        self.runtime = runtime
        self.language = language
        self.labels = LABELS.get(language, LABELS["en"])
        self.links = links
        self._missing = False  # whether the last widget lacked its data

    def render(self, component: str, level: int) -> list[Block] | dict[str, Any] | None:
        if component in SILENT:
            return []
        if component == "full-page.ainur-landing-page":
            value = self._value("ainur")
            return value if isinstance(value, dict) else []
        renderer = self._renderers().get(component)
        if renderer is None:
            return None
        self._missing = False
        try:
            return renderer(level)
        except (KeyError, TypeError, ValueError, AttributeError):
            # Without its data, the failed fetch is in the report already. With it, the data
            # has a new shape, and None lets the census count the component as empty.
            return [] if self._missing else None

    def _renderers(self) -> dict[str, Callable[[int], list[Block]]]:
        return {
            "ui-sections.fayda-max-rewards": self._fayda_max_tiers,
            "ui-sections.fayda-max-faq": self._fayda_max_faq,
            "ui-sections.cashback-categories": self._cashback_categories,
            "ui-sections.discount-merchants": self._club_partners,
            "ui-sections.awards": self._awards,
            "ui-sections.top-awards": self._top_awards,
            "ui-sections.all-currencies": self._currency,
            "tabs.deposit-calculator": self._deposit_calculator,
            "tabs.loan-calculator": self._loan_calculator,
            "tabs.car-loan-calculator": self._car_loan_calculator,
            "tabs.mortgage-calculator": self._mortgage_calculator,
        }

    def _value(self, source: str) -> Any:
        value = self.runtime.get(source, self.language)
        self._missing = self._missing or value is None
        return value

    # -- loyalty programmes ------------------------------------------------------------

    def _fayda_max_tiers(self, level: int) -> list[Block]:
        blocks: list[Block] = []
        for tier in self._value("fayda_max_tiers")["tiers"]:
            items = []
            for reward in tier.get("rewards") or []:
                parts = [_text(reward.get(k)) for k in ("subtitle", "description")]
                detail = " ".join(p for p in parts if p)
                title = _text(reward.get("title"))
                items.append(f"{title}: {detail}" if title and detail else title or detail)
            if _text(tier.get("name")) and items:
                blocks.append(HeadingBlock(level=min(level, 6), text=_text(tier["name"]) or ""))
                blocks.append(ListBlock(ordered=False, items=[i for i in items if i]))
        return blocks

    def _fayda_max_faq(self, level: int) -> list[Block]:
        blocks: list[Block] = []
        for group in self._value("fayda_max_faq")["faqGroups"]:
            for item in group.get("questions") or []:
                question = _text(item.get("question"))
                answer = blocks_to_text(rich_text_blocks(str(item.get("answer") or ""), self.links))
                if question and answer:
                    blocks.append(FaqBlock(question=question, answer=answer))
        return blocks

    def _cashback_categories(self, level: int) -> list[Block]:
        blocks: list[Block] = []
        for group in self._value("cashback_categories"):
            terms = []
            for category in group.get("categories") or []:
                info = category.get("info") or {}
                parts = [
                    _percent(category.get("rate")),
                    _text(category.get("subtitle")),
                    _text(info.get("title")),
                    _text(info.get("subtitle")),
                ]
                label = _text(category.get("title"))
                if label:
                    terms.append(Term(label=label, value="; ".join(p for p in parts if p)))
            if terms:
                blocks.append(TermsBlock(caption=_text(group.get("name")), items=terms))
        return blocks

    def _club_partners(self, level: int) -> list[Block]:
        terms = []
        for partner in sorted(self._value("club_partners"), key=lambda p: str(p.get("name"))):
            label = _text(partner.get("name"))
            parts = [
                _percent(partner.get("rate")),
                _text(partner.get("tagline")),
                ", ".join(partner.get("categories") or []),
            ]
            if label:
                terms.append(Term(label=label, value="; ".join(p for p in parts if p)))
        return [TermsBlock(caption=None, items=terms)] if terms else []

    # -- awards ------------------------------------------------------------------------

    def _awards(self, level: int) -> list[Block]:
        awards = sorted(
            self._value("awards"),
            key=lambda a: (-(a.get("year") or 0), -(a.get("month") or 0), a.get("id") or 0),
        )
        items = []
        for award in awards:
            text = _text(award.get("description")) or _text(award.get("title"))
            if text:
                items.append(f"{award['year']}: {text}" if award.get("year") else text)
        return [ListBlock(ordered=False, items=items)] if items else []

    def _top_awards(self, level: int) -> list[Block]:
        value = self._value("top_awards")
        items = []
        for card in value.get("cards") or []:
            title, detail = _text(card.get("title")), _text(card.get("description"))
            items.append(f"{title}: {detail}" if title and detail else title or detail or "")
        blocks: list[Block] = []
        if _text(value.get("title")):
            blocks.append(HeadingBlock(level=min(level, 6), text=_text(value["title"]) or ""))
        if any(items):
            blocks.append(ListBlock(ordered=False, items=[i for i in items if i]))
        return blocks

    # -- rates -------------------------------------------------------------------------

    def _currency(self, level: int) -> list[Block]:
        rates: dict[str, dict[str, dict[str, Any]]] = {}
        updated = None
        for currency in self._value("currency")["data"]:
            for rate in currency.get("rates") or []:
                details = rate.get("details") or {}
                rates.setdefault(rate.get("type"), {})[currency["currency"]] = details
                updated = updated or details.get("rateDate")
        labels = self.labels
        when = _display_date(updated)
        blocks: list[Block] = []
        for rate_type, tab in zip(CURRENCY_TABS, labels["currency_tabs"], strict=True):
            by_currency = rates.get(rate_type) or {}
            rows = [[labels["currency"], labels["buy"], labels["sell"]]]
            for code, details in by_currency.items():
                rows.append([code, _rate(details.get("buyRate")), _rate(details.get("saleRate"))])
            if len(rows) > 1:
                caption = f"{tab} ({labels['updated']}: {when})" if when else tab
                blocks.append(TableBlock(caption=caption, rows=rows, header_rows=1))
        return blocks

    def _deposit_calculator(self, level: int) -> list[Block]:
        value, labels = self._value("deposit_calculator"), self.labels
        rows_by_key: list[tuple[str, str, dict[str, Any]]] = []
        terms: set[int] = set()
        for currency, payouts in (value.get("rates") or {}).items():
            for payout, by_term in payouts.items():
                rows_by_key.append((currency.upper(), labels.get(payout, payout), by_term))
                terms |= {int(term) for term in by_term}
        ordered = sorted(terms)
        header = [
            labels["currency"],
            labels["payout"],
            *(f"{t} {labels['months']}" for t in ordered),
        ]
        rows = [header]
        for currency, payout, by_term in rows_by_key:
            rows.append([currency, payout, *(_number(by_term.get(str(t))) for t in ordered)])
        amount = _range(value.get("min_amount"), value.get("max_amount"), " ₼")
        blocks: list[Block] = [
            TableBlock(caption=labels["deposit_rates"], rows=rows, header_rows=1)
        ]
        if amount:
            blocks.append(TermsBlock(items=[Term(label=labels["deposit_amount"], value=amount)]))
        return blocks

    def _loan_calculator(self, level: int) -> list[Block]:
        value, labels = self._value("loan_calculator"), self.labels
        terms = [
            (labels["amount"], _range(value.get("min_amount"), value.get("max_amount"), " ₼")),
            (labels["loan_term"], _range(value.get("min_terms"), value.get("max_terms"),
                                         f" {labels['months']}")),
            (labels["annual_rate"], _range(value.get("min_rate"), value.get("max_rate"), "%")),
        ]  # fmt: skip
        return _terms_block(terms)

    def _car_loan_calculator(self, level: int) -> list[Block]:
        value, labels = self._value("car_loan_calculator"), self.labels
        bands = list(labels["term_bands"])
        rows = [[labels["loan_term"], *(labels["car_types"].get(t, t) for t in value["rates"])]]
        for band in bands:
            row = [labels["term_bands"][band]]
            row += [_number(rates.get(band)) for rates in value["rates"].values()]
            rows.append(row)
        down = [
            _percent(rates.get("min_init_payment_pecent")) or ""
            for rates in value["rates"].values()
        ]
        rows.append([labels["min_down_payment"], *down])
        terms = [
            (labels["car_price"], _range(value.get("min_price"), value.get("max_price"), " ₼")),
            (labels["down_payment"], _range(value.get("min_init_payment_percent"),
                                            value.get("max_init_payment_percent"), "%")),
            (labels["loan_term"], _range(value.get("min_term"), value.get("max_term"),
                                         f" {labels['months']}")),
        ]  # fmt: skip
        return [
            TableBlock(caption=labels["car_rates"], rows=rows, header_rows=1),
            *_terms_block(terms),
        ]

    def _mortgage_calculator(self, level: int) -> list[Block]:
        value, labels = self._value("mortgage_calculator"), self.labels
        rates = ", ".join(_percent(rate) or "" for rate in value.get("rates") or [])
        terms = [
            (labels["amount"], _range(value.get("min_amount"), value.get("max_amount"), " ₼")),
            (labels["term"], _range(value.get("min_terms"), value.get("max_terms"),
                                    f" {labels['years']}")),
            (labels["annual_rate"], rates),
        ]  # fmt: skip
        return _terms_block(terms)


def _terms_block(pairs: list[tuple[str, str | None]]) -> list[Block]:
    terms = [Term(label=label, value=value) for label, value in pairs if value]
    return [TermsBlock(items=terms)] if terms else []


def _text(value: Any) -> str | None:
    return (clean(value) or None) if isinstance(value, str) else None


def _number(value: Any) -> str:
    """12 -> "12", 7.25 -> "7.25", missing -> "" (the term is not offered)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)


def _percent(value: Any) -> str | None:
    number = _number(value)
    return f"{number}%" if number else None


def _rate(value: Any) -> str:
    current = value.get("current") if isinstance(value, dict) else value
    if isinstance(current, bool) or not isinstance(current, (int, float)):
        return ""
    return f"{current:.4f}"  # as the currency page shows it


def _range(low: Any, high: Any, unit: str) -> str | None:
    low_text, high_text = _number(low), _number(high)
    if not low_text or not high_text:
        return None
    return f"{low_text}{unit} – {high_text}{unit}"


def _display_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return None
