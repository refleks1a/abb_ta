"""Runtime widgets render the values the site shows, labelled the way its UI labels them."""

from abb_contracts.export import FaqBlock, HeadingBlock, ListBlock, TableBlock, TermsBlock
from abb_scraper.cms import CmsExtractor
from abb_scraper.runtime import RuntimeData, action_value, discover_actions
from abb_scraper.text import LinkCollector
from abb_scraper.widgets import Widgets

LINKS = LinkCollector("https://abb-bank.az/")


def _widgets(language: str, **sources: object) -> Widgets:
    data = RuntimeData({(name, language): value for name, value in sources.items()})
    return Widgets(data, language, LINKS)


def _rate(buy: float, sell: float) -> dict[str, object]:
    return {
        "buyRate": {"current": buy},
        "saleRate": {"current": sell},
        "rateDate": "2026-12-18",
    }


def test_server_action_ids_and_results_are_read_like_the_browser_does() -> None:
    script = (
        'let a=(0,v.createServerReference)("40157d30aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",'
        'v.callServer,void 0,v.findSourceMapURL,"getBranches");'
    )
    assert discover_actions([script]) == {"getBranches": "40157d30" + "a" * 34}
    payload = b'0:{"a":"$@1","f":"","b":"x"}\n1:{"rows":"$2"}\n2:[1,2]\n'
    assert action_value(payload) == {"rows": [1, 2]}


def test_currency_tabs_map_to_the_rate_types_the_page_shows() -> None:
    currency = {
        "data": [
            {"currency": "USD", "rates": [
                {"type": "CASH", "details": _rate(1.697, 1.702)},
                {"type": "STANDARD", "details": _rate(1.7, 1.7)},
                {"type": "VIP1CASH", "details": _rate(1.6985, 1.7015)},
            ]},
        ]
    }  # fmt: skip
    blocks = _widgets("en", currency=currency).render("ui-sections.all-currencies", 2)
    assert isinstance(blocks, list)
    tables = [b for b in blocks if isinstance(b, TableBlock)]
    assert [t.caption for t in tables] == [
        "Cash (Last updated: 18.12.2026)",
        "CBAR (Last updated: 18.12.2026)",
    ]  # internal VIP rates are not on the page, so not exported
    assert tables[0].rows == [["Currency", "Buy", "Sell"], ["USD", "1.6970", "1.7020"]]


def test_deposit_calculator_becomes_a_rate_table_by_currency_payout_and_term() -> None:
    calculator = {
        "min_amount": 300,
        "max_amount": 3000000,
        "rates": {"azn": {"every_year": {"12": 9, "36": 10.5}, "every_month": {"12": 8}}},
    }
    blocks = _widgets("az", deposit_calculator=calculator).render("tabs.deposit-calculator", 3)
    assert isinstance(blocks, list)
    table = blocks[0]
    assert isinstance(table, TableBlock)
    assert table.rows == [
        ["Valyuta", "Faizin ödənilməsi", "12 ay", "36 ay"],
        ["AZN", "Hər il", "9", "10.5"],
        ["AZN", "Hər ay", "8", ""],  # no monthly payout on 36 months
    ]
    assert blocks[1] == TermsBlock(items=[{"label": "Məbləğ", "value": "300 ₼ – 3000000 ₼"}])


def test_car_loan_rates_keep_engine_type_and_term_band() -> None:
    calculator = {
        "min_price": 300, "max_price": 500000, "min_init_payment_percent": 10,
        "max_init_payment_percent": 90, "min_term": 3, "max_term": 60,
        "rates": {"electric": {"under_13": 13, "between_13_and_37": 14, "over_37": 15,
                               "min_init_payment_pecent": 10}},
    }  # fmt: skip
    blocks = _widgets("az", car_loan_calculator=calculator).render("tabs.car-loan-calculator", 3)
    assert isinstance(blocks, list)
    table = blocks[0]
    assert isinstance(table, TableBlock)
    assert table.rows[0] == ["Kredit müddəti", "Elektrik"]
    assert ["13–37 ay", "14"] in table.rows
    assert ["Minimum ilkin ödəniş", "10%"] in table.rows


def test_loyalty_widgets_keep_questions_with_answers_and_tiers_with_rewards() -> None:
    widgets = _widgets(
        "az",
        fayda_max_faq={"faqGroups": [{"type": "COMMON", "questions": [
            {"question": "Fayda Max neçə mərhələdən ibarətdir?",
             "answer": "Fayda Max 4 mərhələdən ibarətdir."}]}]},
        fayda_max_tiers={"tiers": [{"name": "Bürünc", "rewards": [
            {"title": "x1.1 Faydalı keşbek",
             "subtitle": "Qazandığınız Faydalı keşbek 1.1 əmsalına vurulur"}]}]},
    )  # fmt: skip
    assert widgets.render("ui-sections.fayda-max-faq", 3) == [
        FaqBlock(
            question="Fayda Max neçə mərhələdən ibarətdir?",
            answer="Fayda Max 4 mərhələdən ibarətdir.",
        )
    ]
    tiers = widgets.render("ui-sections.fayda-max-rewards", 3)
    assert tiers == [
        HeadingBlock(level=3, text="Bürünc"),
        ListBlock(
            ordered=False,
            items=["x1.1 Faydalı keşbek: Qazandığınız Faydalı keşbek 1.1 əmsalına vurulur"],
        ),
    ]


def test_unknown_components_are_not_widgets_and_known_silent_ones_render_nothing() -> None:
    widgets = _widgets("az")
    assert widgets.render("ui-sections.spain", 2) is None
    assert widgets.render("full-page.service-network", 2) == []  # exported as service points
    assert widgets.render("ui-sections.awards", 2) == []  # source missing: nothing invented


def test_a_widget_whose_data_changed_shape_is_counted_as_empty() -> None:
    widgets = _widgets("az", awards={"items": "in a new shape"})
    extractor = CmsExtractor(LinkCollector("https://abb-bank.az/"), widgets)
    extractor.extract({"title": "P", "sections": [{"__component": "ui-sections.awards", "id": 1}]})
    assert extractor.empty_components == {"ui-sections.awards": 1}


def test_landing_page_data_is_walked_like_a_cms_entry_with_section_headings() -> None:
    ainur = {
        "title": "AI Nur",
        "how_to_use": {
            "title": "Necə istifadə etmək olar?",
            "steps": [{"title": "Süni intellekt köməkçinizi seçin"}],
        },
    }
    extractor = CmsExtractor(LINKS, _widgets("az", ainur=ainur))
    blocks = extractor.extract(
        {"title": "AI Nur", "sections": [{"__component": "full-page.ainur-landing-page"}]}
    )
    headings = [(b.level, b.text) for b in blocks if isinstance(b, HeadingBlock)]
    assert (2, "Necə istifadə etmək olar?") in headings
    steps = next(b for b in blocks if isinstance(b, ListBlock))
    assert steps.ordered
    assert steps.items == ["Süni intellekt köməkçinizi seçin"]
    assert steps.source is not None
    assert steps.source.component == "full-page.ainur-landing-page#how_to_use"
    assert not extractor.empty_components
