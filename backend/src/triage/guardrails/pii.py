"""Reversible PII anonymization, run locally before any text reaches an LLM.

Detection uses Presidio with spaCy NER (persons) and pattern recognizers (e-mail, phone
numbers for Ireland and France, payment cards, IBANs, street addresses, Eircodes).
Detected values are replaced by stable tokens (``<PERSON_1>``, ``<EMAIL_1>``...): the same
value always gets the same token within a text, so the LLM can still reason about it
("<PERSON_1> asked twice"), and ``deanonymize`` restores the values in the final answer.

Business references (order, invoice, refund numbers...) are never masked: the agent needs
them to look orders up, and they identify a purchase, not a person.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from presidio_analyzer import (
    AnalyzerEngine,
    Pattern,
    PatternRecognizer,
    RecognizerRegistry,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    IbanRecognizer,
    PhoneRecognizer,
    SpacyRecognizer,
)

from triage.domain.taxonomy import Language, PiiType

SPACY_MODELS: Final = {Language.EN: "en_core_web_md", Language.FR: "fr_core_news_md"}
SCORE_THRESHOLD: Final = 0.4

_PRESIDIO_TO_PII: Final = {
    "PERSON": PiiType.PERSON,
    "EMAIL_ADDRESS": PiiType.EMAIL,
    "PHONE_NUMBER": PiiType.PHONE,
    "STREET_ADDRESS": PiiType.ADDRESS,
    "POSTAL_CODE": PiiType.ADDRESS,
    "CREDIT_CARD": PiiType.PAYMENT_CARD,
    "IBAN_CODE": PiiType.IBAN,
}

# Our own references and public contact details: never personal data.
_ALLOWLIST: Final = re.compile(
    r"\b(?:ORD-\d{6}|INV-\d{4}-\d{6}|RFD-\d{6}|CUS-\d{5}|TCK-(?:FR-)?\d{6})\b"
    r"|\b[\w.+-]+@lumen-shop\.example\b|\+353 1 555 0199|\bLumen\b"
)

_CASE_SENSITIVE: Final = re.DOTALL | re.MULTILINE  # Presidio's default adds IGNORECASE

_EN_STREET_TYPES: Final = (
    "Street|St|Road|Rd|Avenue|Ave|Lane|Drive|Park|Place|Terrace|Close|Court|Crescent|"
    "Square|Way|Grove|View|Hill|Row|Quay|Walk|Green|Gardens|Heights|Manor|Lawn|Rise|"
    "Wood|Glen|Mews|Bay|Parade|Boulevard"
)
_FR_STREET_TYPES: Final = (
    "rue|avenue|av|boulevard|bd|chemin|place|allée|allee|impasse|quai|route|cours|"
    "square|passage|rond-point|voie|sentier|résidence|residence|lotissement"
)
_EIRCODE: Final = r"[A-Z]\d{2} ?[A-Z0-9]{4}"


def _address_recognizers(language: Language) -> list[PatternRecognizer]:
    if language is Language.EN:
        street = Pattern(
            "en_street",
            rf"\b\d{{1,4}}[A-Za-z]?,?\s+(?:[A-Z][\w'\u2019-]+\s+){{1,4}}(?:{_EN_STREET_TYPES})\.?"
            rf"(?:,?\s*{_EIRCODE})?(?:,?\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)?\b",
            0.85,
        )
        postal = Pattern("eircode", rf"\b{_EIRCODE}\b", 0.5)
    else:
        street = Pattern(
            "fr_street",
            rf"(?:\b\d{{1,4}}(?:\s?(?:bis|ter))?,?\s+)?\b(?i:{_FR_STREET_TYPES})\.?\s+"
            r"(?:(?:de|du|des|de la|d'|l')\s*)?(?:[A-ZÀ-Ý][\w'\u2019-]+\s?){1,4}"
            r"(?:,?\s*\d{5}(?:\s+[A-ZÀ-Ý][\w'\u2019-]+)?)?",
            0.85,
        )
        postal = Pattern("fr_postcode_city", r"\b\d{5}\s+[A-ZÀ-Ý][a-zà-ÿ'\u2019-]{2,}", 0.5)
    return [
        PatternRecognizer(
            supported_entity="STREET_ADDRESS",
            patterns=[street],
            supported_language=language.value,
            global_regex_flags=_CASE_SENSITIVE,
        ),
        PatternRecognizer(
            supported_entity="POSTAL_CODE",
            patterns=[postal],
            supported_language=language.value,
            global_regex_flags=_CASE_SENSITIVE,
        ),
    ]


# Presidio's e-mail recognizer validates the top-level domain against the public suffix
# list and misses e.g. "x@mail.example": for privacy, any address-shaped string is masked.
_EMAIL: Final = Pattern("email", r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", 0.9)

# Statistical NER misses names in the most explicit phrasings ("My name is Yasmin Raleigh").
# Presidio compiles with the `regex` module, which allows variable-length lookbehinds: only
# the name itself is matched. Names must start with a capital letter.
_NAME: Final = (
    r"[A-ZÀ-Ý][\w\u2019'-]+"
    # further name parts, possibly after a lower-case particle: "de Lacy", "van der Berg"
    r"(?:[ -](?:(?:de|du|des|da|di|van|von|der|den|le|la|mac|mc|o')\s)*[A-ZÀ-Ý][\w\u2019'-]+){0,2}"
)
_NAME_CONTEXT: Final = {
    Language.EN: r"(?i:my name is|my name's|i am|i'm|this is|signed|regards,?|bills? from|"
    r"invoices? from|receipts? from|on behalf of)",
    Language.FR: r"(?i:je m'appelle|je m\u2019appelle|je suis|mon nom est|moi c'est|"
    r"cordialement,?|factures? de|au nom de)",
}

# Words the statistical NER sometimes tags as persons in support tickets.
_NOT_A_PERSON: Final = frozenset(
    {
        "premium", "standard", "business", "gold", "basic", "pro", "platinum", "freemium",
        "free", "family", "student", "lumen", "plus", "lumen plus", "entreprise",
        *(city.casefold() for city in ("Dublin", "Cork", "Galway", "Limerick", "Waterford",
          "Kilkenny", "Sligo", "Athlone", "Drogheda", "Dundalk", "Bray", "Navan", "Ennis",
          "Tralee", "Wexford", "Paris", "Lyon", "Marseille", "Toulouse", "Nice", "Nantes",
          "Strasbourg", "Montpellier", "Bordeaux", "Lille", "Rennes", "Reims", "Grenoble",
          "Dijon", "Angers")),
    }
)  # fmt: skip


def _context_recognizers(language: Language) -> list[PatternRecognizer]:
    lang = language.value
    return [
        PatternRecognizer(
            supported_entity="EMAIL_ADDRESS", patterns=[_EMAIL], supported_language=lang
        ),
        PatternRecognizer(
            supported_entity="PERSON",
            patterns=[
                Pattern(
                    "name_in_context",
                    rf"(?<=\b{_NAME_CONTEXT[language]}\s+){_NAME}",
                    0.9,
                )
            ],
            supported_language=lang,
            global_regex_flags=_CASE_SENSITIVE,
        ),
    ]


def _plausible_person(text: str) -> bool:
    """Filter statistical-NER noise: typos, lower-case words, glued identifiers, jargon."""
    return (
        text[:1].isupper()
        and not any(ch.isdigit() for ch in text)
        and text.casefold().strip() not in _NOT_A_PERSON
        and not all(word.casefold() in _NOT_A_PERSON for word in text.split())
    )


def build_analyzer(models: Mapping[Language, str] = SPACY_MODELS) -> AnalyzerEngine:
    provider = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [
                {"lang_code": lang.value, "model_name": name} for lang, name in models.items()
            ],
            "ner_model_configuration": {
                # spaCy labels: PERSON (English models), PER (French models).
                "model_to_presidio_entity_mapping": {"PERSON": "PERSON", "PER": "PERSON"},
                "low_confidence_score_multiplier": 0.4,
                "low_score_entity_names": [],
            },
        }
    )
    registry = RecognizerRegistry(supported_languages=[lang.value for lang in models])
    for language in models:
        lang = language.value
        for recognizer in (
            SpacyRecognizer(supported_language=lang, supported_entities=["PERSON"]),
            *_context_recognizers(language),
            PhoneRecognizer(supported_language=lang, supported_regions=("IE", "FR", "GB")),
            CreditCardRecognizer(supported_language=lang),
            IbanRecognizer(supported_language=lang),
            *_address_recognizers(language),
        ):
            registry.add_recognizer(recognizer)
    return AnalyzerEngine(
        nlp_engine=provider.create_engine(),
        registry=registry,
        supported_languages=[lang.value for lang in models],
    )


@lru_cache(maxsize=1)
def default_analyzer() -> AnalyzerEngine:
    """Loading spaCy models takes seconds: build once per process."""
    return build_analyzer()


@dataclass(frozen=True, slots=True)
class PiiEntity:
    type: PiiType
    start: int
    end: int
    text: str
    score: float


@dataclass(frozen=True, slots=True)
class AnonymizedText:
    text: str
    mapping: dict[str, str]  # token -> original value
    entities: list[PiiEntity]


def _select(results: Iterable[RecognizerResult], text: str) -> list[RecognizerResult]:
    """Keep the best non-overlapping results (higher score, then longer span)."""
    protected = [(m.start(), m.end()) for m in _ALLOWLIST.finditer(text)]
    candidates = sorted(
        (
            r
            for r in results
            if r.entity_type in _PRESIDIO_TO_PII
            and not any(r.start < end and start < r.end for start, end in protected)
        ),
        key=lambda r: (-r.score, -(r.end - r.start), r.start),
    )
    candidates = [
        r
        for r in candidates
        if r.entity_type != "PERSON" or _plausible_person(text[r.start : r.end])
    ]
    chosen: list[RecognizerResult] = []
    for result in candidates:
        if all(result.end <= c.start or c.end <= result.start for c in chosen):
            chosen.append(result)
    return sorted(chosen, key=lambda r: r.start)


class PiiAnonymizer:
    def __init__(self, analyzer: AnalyzerEngine | None = None) -> None:
        self._analyzer = analyzer or default_analyzer()

    def detect(self, text: str, language: Language) -> list[PiiEntity]:
        results = self._analyzer.analyze(
            text=text, language=language.value, score_threshold=SCORE_THRESHOLD
        )
        return [
            PiiEntity(
                type=_PRESIDIO_TO_PII[r.entity_type],
                start=r.start,
                end=r.end,
                text=text[r.start : r.end],
                score=r.score,
            )
            for r in _select(results, text)
        ]

    def anonymize(self, text: str, language: Language) -> AnonymizedText:
        entities = self.detect(text, language)
        token_for: dict[tuple[PiiType, str], str] = {}
        counters: dict[PiiType, int] = {}
        mapping: dict[str, str] = {}
        parts: list[str] = []
        cursor = 0
        for entity in entities:
            key = (entity.type, entity.text.casefold())
            if key not in token_for:
                counters[entity.type] = counters.get(entity.type, 0) + 1
                token = f"<{entity.type.value.upper()}_{counters[entity.type]}>"
                token_for[key] = token
                mapping[token] = entity.text
            parts.append(text[cursor : entity.start])
            parts.append(token_for[key])
            cursor = entity.end
        parts.append(text[cursor:])
        return AnonymizedText(text="".join(parts), mapping=mapping, entities=entities)


def deanonymize(text: str, mapping: Mapping[str, str]) -> str:
    """Put the original values back (tokens the model dropped are simply absent)."""
    if not mapping:
        return text
    pattern = re.compile("|".join(re.escape(token) for token in mapping))
    return pattern.sub(lambda m: mapping[m.group(0)], text)
