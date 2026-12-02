"""Presidio + spaCy anonymization. Needs the spaCy models (backend dependencies).

Skipped locally when the models are not installed; required in CI.
"""

import importlib.util
import os

import pytest

from triage.data.tickets import PiiSpan
from triage.domain.taxonomy import Language, PiiType
from triage.evaluation.guardrails import leaks
from triage.guardrails.pii import PiiAnonymizer, deanonymize

_MODELS = ("en_core_web_md", "fr_core_news_md")
_missing = [m for m in _MODELS if importlib.util.find_spec(m) is None]
if _missing and not os.environ.get("CI"):
    pytest.skip(f"spaCy models not installed: {_missing}", allow_module_level=True)


@pytest.fixture(scope="module")
def anonymizer() -> PiiAnonymizer:
    return PiiAnonymizer()


@pytest.mark.parametrize(
    ("language", "text", "secrets", "expected_types"),
    [
        (
            Language.EN,
            "Hi, I'm Tiffany Durning, my email is tiffany.durning@example.com, call 085 554 1240.",
            ["Durning", "tiffany.durning@example.com", "554 1240"],
            {PiiType.PERSON, PiiType.EMAIL, PiiType.PHONE},
        ),
        (
            Language.EN,
            "Please send it to 54 Frawley Street, Y03 85NT Cork.",
            ["Frawley", "Y03 85NT"],
            {PiiType.ADDRESS},
        ),
        (
            Language.FR,
            "Bonjour, je suis Stéphanie Perret, joignable au 03 62 82 38 27.",
            ["Perret", "62 82 38 27"],
            {PiiType.PERSON, PiiType.PHONE},
        ),
        (
            Language.FR,
            "Mon adresse est 81, boulevard Nicolas Fournier, 44958 Toulouse.",
            ["Fournier", "44958"],
            {PiiType.ADDRESS},
        ),
        (
            Language.EN,
            "My card 4111 1111 1111 1111 was charged twice.",
            ["4111 1111 1111 1111"],
            {PiiType.PAYMENT_CARD},
        ),
    ],
)
def test_personal_data_is_masked(
    anonymizer: PiiAnonymizer,
    language: Language,
    text: str,
    secrets: list[str],
    expected_types: set[PiiType],
) -> None:
    result = anonymizer.anonymize(text, language)

    for secret in secrets:
        assert secret not in result.text
    assert expected_types <= {e.type for e in result.entities}
    assert deanonymize(result.text, result.mapping) == text


def test_business_references_and_support_contacts_are_kept(anonymizer: PiiAnonymizer) -> None:
    text = (
        "Order ORD-104512, invoice INV-2026-001234: I emailed support@lumen-shop.example "
        "and called +353 1 555 0199."
    )

    result = anonymizer.anonymize(text, Language.EN)

    assert result.text == text
    assert result.mapping == {}


def test_same_value_gets_the_same_token(anonymizer: PiiAnonymizer) -> None:
    text = "Write to jane.roe@example.org. Again: jane.roe@example.org! Or bob@example.net."

    result = anonymizer.anonymize(text, Language.EN)

    assert result.text.count("<EMAIL_1>") == 2
    assert "<EMAIL_2>" in result.text
    assert len(result.mapping) == 2


def test_leak_rule_matches_the_evaluation_definition() -> None:
    address = PiiSpan(type=PiiType.ADDRESS, value="54 Frawley Street, Y03 85NT Cork")

    assert not leaks(address, "Send it to <ADDRESS_1> Cork")  # the city alone is fine
    assert leaks(address, "Send it to 54 Frawley Street")
    assert leaks(PiiSpan(type=PiiType.PHONE, value="085 554 1240"), "call 0855541240")
