"""Guardrails on answers: screen questions with OpenAI moderation, and replace answers that
cite no source with a fixed sentence in the reply's language.

The fixed sentences are written here, not by the model, so an unsupported answer can never
reach the reader as fact. That includes every reply that is not checked for citations: the
question "which card?" and a comparison cell without a source.
"""

import logging
import re
from typing import Literal, Protocol

import openai
from openai import AsyncOpenAI

log = logging.getLogger(__name__)

Language = Literal["az", "en", "ru"]

# Letters Azerbaijani has and English does not. People often type Azerbaijani without them,
# so they prove Azerbaijani but their absence does not prove English.
_AZERBAIJANI = set("əğıışçöüƏĞİŞÇÖÜ")
# Common words of Azerbaijani typed without its letters, which no English question uses.
_AZERBAIJANI_WORDS = frozenset(
    (
        "nedir nece necedir hansi harada haradadir hardadir haqqinda ucun kimdir varmi "
        "bilerem edim olunur kredit kart karti kartin kartinda kartim faiz faizi komissiya "
        "filial filiali bankomat hesab hesabi odenis kodu kodunu nomresi unvani deyin edin "
        "gosterin sadalayin olar lazimdir zehmet ne qeder qederdir mumkundur muddeti kreditin "
        "krediti kreditinin"
    ).split()
)
# Common English words that Azerbaijani typed without its letters never uses.
_ENGLISH_WORDS = frozenset(
    (
        "the what which who when where why how does did are could should would my "
        "you your its and or of for with from about compare list show tell give much many get have"
    ).split()
)
_WORDS = re.compile(r"[^\W\d_]+")

NOT_FOUND: dict[Language, str] = {
    "az": "Yüklənmiş ABB məlumatlarında bu sualın cavabı tapılmadı. "
    "Sualı başqa cür ifadə etməyə çalışın.",
    "en": "The uploaded ABB data doesn't contain an answer to this. Try asking it another way.",
    "ru": "В загруженных данных ABB нет ответа на этот вопрос. "
    "Попробуйте сформулировать его иначе.",
}

DECLINED: dict[Language, str] = {
    "az": "Bu mövzuda kömək edə bilmərəm. "
    "ABB Bankın məhsul və xidmətləri ilə bağlı suallara cavab verə bilərəm.",
    "en": "I can't help with that. I can answer questions about ABB Bank's products and services.",
    "ru": "С этим я помочь не могу. Я отвечаю на вопросы о продуктах и услугах банка ABB.",
}

# A comparison cell whose card's sources state no value for the attribute.
NOT_STATED: dict[Language, str] = {
    "az": "Yüklənmiş məlumatlarda tapılmadı",
    "en": "Not found in the uploaded data",
    "ru": "Не найдено в загруженных данных",
}

WHICH_CARD: dict[Language, str] = {
    "az": "Hansı kartı nəzərdə tutursunuz?",
    "en": "Which card do you mean?",
    "ru": "Какую карту вы имеете в виду?",
}

WHICH_PRODUCT: dict[Language, str] = {
    "az": "Hansı məhsulu nəzərdə tutursunuz?",
    "en": "Which product do you mean?",
    "ru": "Какой продукт вы имеете в виду?",
}


def shown_language(text: str) -> Language | None:
    """Azerbaijani, English or Russian, when the text shows which. A quarter or more
    Cyrillic letters is Russian: Russian text often names products in Latin letters, and the
    others rarely use Cyrillic at all. Between the other two, the words decide: those with a
    letter only Azerbaijani has, or common in it, against common English ones. Capitalized
    words with such a letter do not count against English, as names keep their letters:
    "Where is the Nərimanov branch?"."""
    cyrillic = sum("а" <= char.lower() <= "я" or char in "ёЁ" for char in text)
    latin = sum((char.isascii() and char.isalpha()) or char in _AZERBAIJANI for char in text)
    if cyrillic and cyrillic * 4 >= cyrillic + latin:
        return "ru"
    words = _WORDS.findall(text)
    spelled = [word for word in words if any(char in _AZERBAIJANI for char in word)]
    azerbaijani = sum(word[0].islower() for word in spelled) + sum(
        word.lower() in _AZERBAIJANI_WORDS for word in words
    )
    english = sum(word.lower() in _ENGLISH_WORDS for word in words)
    if english and english >= azerbaijani:
        return "en"
    return "az" if azerbaijani or spelled else None


def language_of(text: str) -> Language:
    """The language the text shows, or English when nothing does."""
    return shown_language(text) or "en"


class ModerationError(Exception):
    """The moderation check could not run; the question is answered anyway."""


class Moderator(Protocol):
    model: str

    async def flagged(self, text: str) -> bool:
        """Whether the text breaks the usage policies. Raises ModerationError on failure."""
        ...


class OpenAIModerator:
    """OpenAI's moderation endpoint: free, and separate from the answer model."""

    def __init__(self, api_key: str, model: str) -> None:
        self.model = model
        self._client = AsyncOpenAI(api_key=api_key, max_retries=1, timeout=10)

    async def flagged(self, text: str) -> bool:
        try:
            response = await self._client.moderations.create(model=self.model, input=text)
        except openai.OpenAIError as exc:
            raise ModerationError(f"Moderation failed: {type(exc).__name__}") from exc
        return any(result.flagged for result in response.results)
