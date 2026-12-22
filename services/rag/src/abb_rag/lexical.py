"""Keyword search terms for PostgreSQL's `simple` text-search configuration.

The `simple` configuration lowercases words and keeps them whole, so a question's
"kartında" would never match a passage's "kart". Each question word is therefore lowered
the way PostgreSQL lowers it, common question words are dropped, common Azerbaijani,
Russian and English endings are stripped, and what remains is matched as a prefix
("kartında" → `kart:*`, which matches "kart", "kartı", "kartlar").

Many people type Azerbaijani without its own letters ("voen" for "VÖEN"), so both sides are
compared without them: "ə" counts as "e", "ş" as "s", and so on (`fold`).

Passages are indexed with their page title and headings at weight A and their text at
weight B (see `LEXICAL_DOCUMENT`), so a word in a title counts more than one in the body.
"""

import re
from itertools import pairwise

from sqlalchemy import ColumnElement, literal_column

MAX_TERMS = 10

# Letters and digits; hyphens and apostrophes split words, as PostgreSQL's parser does.
_WORD = re.compile(r"[^\W_]+")
_CYRILLIC = re.compile(r"[а-яё]")
_PLAIN = str.maketrans("çəğıöşü", "cegiosu")

# Common endings, longest first: case, possession, plural and the copula. Stripping
# stops at 3 letters, and words of 4 letters or fewer are kept whole.
_AZ_ENDINGS = sorted(
    set(
        "larının lərinin larına lərinə ların lərin ları ləri lara lərə ndakı ndəki dakı dəki "
        "ndan ndən nda ndə dan dən lar lər nın nin nun nün dır dir dur dür sı si su sü "
        "ın in un ün da də ya yə nı ni nu nü ı i u ü a ə".translate(_PLAIN).split()
    ),
    key=len,
    reverse=True,
)
_RU_ENDINGS = sorted(
    (
        "иями ями ами его ого ему ому ыми ими ых их ая яя ое ее ые ие ый ий ой ей ом ем ам "
        "ям ах ях ов ев ть ет ют ут ит ат ят ия ья ью ию а я о е ы и у ю ь й"
    ).split(),
    key=len,
    reverse=True,
)
_EN_ENDINGS = ("ing", "ed", "es", "s")

# Question and function words that would match almost every passage.
STOPWORDS = frozenset(
    (
        # Azerbaijani
        "nə ne nədir nedir necə nece neçə nəyə neye hansı hansi hara harada harda haqqında "
        "haqqinda üçün ucun ilə ile və ve bu o bir var varmı varmi mı mi mu mü olan olur "
        "olar edə ede edim etmək etmek edir bilərəm bilerem mən men mənim menim məni meni "
        "siz sizin da də de ki kimi daha çox cox ən qədər qeder dır dir kim kimdir nin nın "
        "zəhmət zehmet lazımdır lazimdir sadalayın sadala göstərin göstər deyin izah edin "
        # The bank's own name: 44% of passages hold it, and every question means it.
        "abb "
        # English
        "what which who whom where when how why is are was were be been the a an of for "
        "to in on at by with and or do does did can could i my me you your it its there "
        "this that any much many about from have has will would should please tell list "
        "show give explain want need use using used get like own "
        # Russian
        "что как какой какая какие каков какова где когда почему ли и в во на с со по для "
        "о об от до у я мой моя мне меня вы ваш это есть можно сколько же бы не а или к из "
        "за при все всё весь перечислите расскажите скажите покажите назовите"
    )
    .translate(_PLAIN)
    .split()
)


def lower(text: str) -> str:
    """Lowercase as PostgreSQL does in this database: "İ" becomes "i", not "i" plus a dot."""
    return text.replace("İ", "i").lower()


def fold(text: str) -> str:
    """Lowercase, with Azerbaijani's own letters as people type them without: "vöen", "voen"."""
    return lower(text).translate(_PLAIN)


def _strip(word: str, endings: tuple[str, ...] | list[str], keep: int, passes: int) -> str:
    for _ in range(passes):
        if len(word) <= 4:
            break
        ending = next(
            (end for end in endings if word.endswith(end) and len(word) - len(end) >= keep),
            None,
        )
        if ending is None:
            break
        word = word[: -len(ending)]
    return word


def stem(word: str) -> str:
    """A crude stem: strips common endings so a prefix match finds other forms."""
    if _CYRILLIC.search(word):
        return _strip(word, _RU_ENDINGS, keep=4, passes=1)
    stripped = _strip(word, _AZ_ENDINGS, keep=3, passes=3)
    if stripped != word:
        return stripped
    if word.endswith("ss"):
        return word
    return _strip(word, _EN_ENDINGS, keep=3, passes=1)


def _operands(question: str) -> list[str | None]:
    """Each word of the question as a `to_tsquery` operand (`stem:*` for words, the exact
    token for numbers), or None where a question or function word stood."""
    operands: list[str | None] = []
    for word in _WORD.findall(fold(question)):
        if word in STOPWORDS or (len(word) < 2 and not word.isdigit()):
            operands.append(None)
        elif word.isdigit():
            operands.append(word)
        else:
            stemmed = stem(word)
            operands.append(None if stemmed in STOPWORDS else f"{stemmed}:*")
    return operands


def query_terms(question: str) -> list[str]:
    """The question's search terms, in order of first appearance, at most `MAX_TERMS`."""
    return list(dict.fromkeys(term for term in _operands(question) if term))[:MAX_TERMS]


def query_phrases(question: str) -> list[str]:
    """Adjacent search terms as phrase queries ("baş ofisi" becomes `baş:* <-> ofi:*`).
    A passage holding the phrase is about the thing named, not about one of its words."""
    operands = _operands(question)
    pairs = (
        f"{first} <-> {second}"
        for first, second in pairwise(operands)
        if first and second and first != second
    )
    return list(dict.fromkeys(pairs))[: MAX_TERMS // 2]


# What a passage is about, indexed at weight A: its page title and headings, a table's
# row labels ("SWIFT kodu: IBAZAZ2X" gives "SWIFT kodu") and an FAQ entry's question.
# The passage text follows at weight B, all without Azerbaijani's own letters, as in `fold`.
# Migration 0005 holds a frozen copy for snapshots that existed before it.
_PLAIN_SQL = "translate({}, 'ÇçƏəĞğIıİÖöŞşÜü', 'cceeggiiioossuu')"
_ABOUT = _PLAIN_SQL.format(
    "rag.pages.title || ' ' || array_to_string(rag.passages.heading_path, ' ')"
)
_LABELS = _PLAIN_SQL.format(r"""CASE rag.passages.passage_type
    WHEN 'table' THEN coalesce((
        SELECT string_agg(label[1], ' ')
        FROM regexp_matches(rag.passages.display_text, '^([^:\n]{1,80}):', 'gn') AS label
    ), '')
    WHEN 'faq' THEN split_part(rag.passages.display_text, E'\n', 1)
    ELSE ''
    END""")
_TEXT = _PLAIN_SQL.format("rag.passages.display_text")
LEXICAL_SQL = f"""
setweight(to_tsvector('simple', {_ABOUT}), 'A')
|| setweight(to_tsvector('simple', {_LABELS}), 'A')
|| setweight(to_tsvector('simple', {_TEXT}), 'B')
"""


def lexical_document() -> ColumnElement[str]:
    """The indexed text of a passage, for an UPDATE of `rag.passages` FROM `rag.pages`."""
    return literal_column(LEXICAL_SQL)
