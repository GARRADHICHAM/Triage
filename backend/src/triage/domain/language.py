"""Cheap English/French detection (stop-word counts), for tickets submitted without one."""

import re
from typing import Final

from triage.domain.taxonomy import Language

_FR: Final = frozenset(
    [
        "le",
        "la",
        "les",
        "de",
        "des",
        "du",
        "et",
        "est",
        "je",
        "vous",
        "votre",
        "vos",
        "mon",
        "ma",
        "mes",
        "pour",
        "une",
        "un",
        "pas",
        "que",
        "qui",
        "sur",
        "avec",
        "nous",
        "notre",
        "commande",
        "colis",
        "remboursement",
        "facture",
        "bonjour",
        "merci",
    ]
)
_EN: Final = frozenset(
    [
        "the",
        "and",
        "is",
        "i",
        "you",
        "your",
        "my",
        "for",
        "a",
        "an",
        "not",
        "that",
        "which",
        "on",
        "with",
        "we",
        "our",
        "order",
        "parcel",
        "refund",
        "invoice",
        "hello",
        "thanks",
        "please",
        "of",
        "to",
    ]
)
_WORD: Final = re.compile(r"[a-zà-ÿ']+")


def detect_language(text: str) -> Language:
    words = _WORD.findall(text.lower())
    fr = sum(w in _FR for w in words)
    en = sum(w in _EN for w in words)
    return Language.FR if fr > en else Language.EN
