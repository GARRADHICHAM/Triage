"""Classification result shared by every classifier implementation."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from triage.domain.taxonomy import INTENT_CATEGORY, Category, Intent, Language, Urgency
from triage.llm.usage import LlmUsage


class ClassifierSource(StrEnum):
    BASELINE = "baseline"  # TF-IDF + logistic regression, local
    LLM = "llm"  # fast-tier LLM


@dataclass(frozen=True, slots=True)
class Classification:
    intent: Intent
    urgency: Urgency
    confidence: float  # 0..1; for the baseline, the intent probability
    source: ClassifierSource
    usages: tuple[LlmUsage, ...] = ()

    @property
    def category(self) -> Category:
        return INTENT_CATEGORY[self.intent]


class Classifier(Protocol):
    async def classify(
        self, text: str, language: Language, *, ticket_ref: str | None = None
    ) -> Classification: ...
