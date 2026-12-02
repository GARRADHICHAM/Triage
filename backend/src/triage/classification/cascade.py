"""Cascade: the free local model answers when it is confident, the LLM otherwise.

The baseline handles a ticket only if (a) it was trained on the ticket's language and
(b) its intent probability reaches ``threshold``. The threshold is tuned on the dev split
(``tune_threshold``), never on the golden set, without any LLM call: it is the lowest
confidence at which the baseline is at least as accurate as the target.
"""

from collections.abc import Sequence

from triage.classification.baseline import BaselineClassifier, BaselinePrediction
from triage.classification.types import Classification, Classifier
from triage.domain.taxonomy import Intent, Language

DEFAULT_THRESHOLD = 0.9


class CascadeClassifier:
    def __init__(
        self,
        baseline: BaselineClassifier,
        fallback: Classifier,
        *,
        threshold: float = DEFAULT_THRESHOLD,
    ) -> None:
        self._baseline = baseline
        self._fallback = fallback
        self.threshold = threshold

    async def classify(
        self, text: str, language: Language, *, ticket_ref: str | None = None
    ) -> Classification:
        if self._baseline.supports(language):
            local = await self._baseline.classify(text, language, ticket_ref=ticket_ref)
            if local.confidence >= self.threshold:
                return local
        return await self._fallback.classify(text, language, ticket_ref=ticket_ref)


def tune_threshold(
    predictions: Sequence[BaselinePrediction],
    truth: Sequence[Intent],
    *,
    target_accuracy: float = 0.98,
    candidates: Sequence[float] = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.98),
) -> tuple[float, list[tuple[float, float, float]]]:
    """Lowest threshold whose kept predictions reach ``target_accuracy``.

    Returns the threshold and, per candidate: (threshold, coverage, accuracy on covered).
    """
    table: list[tuple[float, float, float]] = []
    chosen = max(candidates)
    for threshold in sorted(candidates):
        kept = [
            p.intent == t
            for p, t in zip(predictions, truth, strict=True)
            if p.intent_confidence >= threshold
        ]
        coverage = len(kept) / len(truth) if truth else 0.0
        accuracy = sum(kept) / len(kept) if kept else 0.0
        table.append((threshold, coverage, accuracy))
    for threshold, _coverage, accuracy in table:
        if accuracy >= target_accuracy:
            chosen = threshold
            break
    return chosen, table
