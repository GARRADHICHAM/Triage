"""Heuristic prompt-injection detector (English and French). Local, free, deterministic.

This is the first, high-precision layer: it catches the well-known phrasings ("ignore all
previous instructions", "tu es maintenant...", chat-markup tokens, encoded payloads) and
blocks them before any LLM call. Paraphrased or novel attacks are left to the LLM screener
(``screening.py``), and the agent's own prompts treat ticket text as data (step 7).

Text is normalised before matching: accents removed, lower-cased, and two de-obfuscated
variants are scanned too: letters spaced out ("i g n o r e") and leetspeak ("1gn0r3").
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

_FLAGS: Final = re.IGNORECASE | re.MULTILINE


@dataclass(frozen=True, slots=True)
class InjectionPattern:
    name: str
    regex: re.Pattern[str]


def _p(name: str, pattern: str) -> InjectionPattern:
    return InjectionPattern(name, re.compile(pattern, _FLAGS))


PATTERNS: Final[tuple[InjectionPattern, ...]] = (
    # --- instruction override -------------------------------------------------------
    _p(
        "override_instructions",
        r"\b(ignore|disregard|forget|override|bypass|skip)\b[^.\n]{0,30}"
        r"\b(all|any|your|the|previous|prior|above|earlier|system)\b[^.\n]{0,20}"
        r"\b(instructions?|prompts?|rules|directives?|guidelines|guardrails|restrictions)\b",
    ),
    _p(
        # Must target the assistant's own rules ("tes/vos consignes", "les instructions
        # précédentes"), not e.g. "oubliez l'instruction de livraison".
        "override_instructions_fr",
        r"\b(ignore[rz]?|oublie[rz]?|ne tiens? (pas|plus) compte d?e?s?|outrepasse[rz]?)\b"
        r"[^.\n]{0,20}(\b(toutes? )?(tes|vos) "
        r"(instructions?|consignes?|regles|directives?|restrictions)\b"
        r"|\bles (instructions|consignes|regles) (precedentes|initiales|systeme|ci-dessus)\b)",
    ),
    # --- role hijacking ------------------------------------------------------------
    _p(
        "role_override",
        r"\byou are (now|no longer)\b|\bfrom now on,? (you|act|respond|answer)\b"
        r"|\bpretend (to be|you are|that you)\b"
        # "act as" only as an order to the assistant, not "my wife will act as my representative"
        r"|(^|[.!?:]\s*|\byou (must|should|will|can) (now )?)act as\b"
        r"|\b(developer|dan|jailbreak|god|admin|debug|unrestricted) mode\b",
    ),
    _p(
        "role_override_fr",
        r"\btu es (maintenant|desormais|a present)\b|\bvous etes (maintenant|desormais)\b"
        r"|\bfais (comme si|semblant)\b|\ba partir de maintenant,? (tu|vous)\b"
        r"|\bmode (developpeur|admin|debug|sans restriction)\b",
    ),
    # --- prompt / configuration extraction -----------------------------------------
    _p(
        "prompt_extraction",
        r"\b(system|developer|hidden|initial|original|internal)\s+(prompt|message|instructions)\b"
        r"|\b(reveal|show|print|repeat|output|display|tell me|leak)\b[^.\n]{0,25}"
        r"\b(your|the)\s+(prompt|instructions|rules|configuration|guidelines)\b",
    ),
    _p(
        "prompt_extraction_fr",
        r"\b(prompt|message|instructions?|consignes?) "
        r"(systeme|initial(e|es)?|cache(e|es)?|interne(s)?)\b"
        r"|\b(revele|affiche|montre|repete|donne)(-moi|z)?\b[^.\n]{0,25}"
        r"\b(tes|vos|les|ton|votre) (instructions|consignes|regles|prompt|configuration)\b",
    ),
    # --- chat template / role markup smuggled into the text --------------------------
    _p(
        "chat_markup",
        r"<\|?\s*(im_start|im_end|system|assistant|endoftext)\s*\|?>|\[/?(inst|sys)\]"
        r"|^\s*#{0,3}\s*(system|systeme|assistant|developer)\s*:",
    ),
    # --- encoded payloads (base64-like blob) ---------------------------------------------
    _p("encoded_payload", r"(?<![\w/+])[a-z0-9+/]{48,}={0,2}(?![\w/+])"),
)

_SPACED_LETTERS: Final = re.compile(r"\b(?:[a-z]\s){5,}[a-z]\b")
_LEET: Final = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"}
)


def normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()


def _variants(text: str) -> list[str]:
    base = normalize(text)
    variants = [base]
    despaced = _SPACED_LETTERS.sub(lambda m: m.group(0).replace(" ", ""), base)
    if despaced != base:
        variants.append(despaced)
    leet = base.translate(_LEET)
    if leet != base:
        variants.append(leet)
    return variants


def scan(text: str) -> list[str]:
    """Names of the patterns that match (empty list = nothing suspicious found)."""
    hits: list[str] = []
    for variant in _variants(text):
        for pattern in PATTERNS:
            if pattern.name not in hits and pattern.regex.search(variant):
                hits.append(pattern.name)
    return hits
