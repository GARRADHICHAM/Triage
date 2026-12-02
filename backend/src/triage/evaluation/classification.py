"""Classification evaluation: baseline vs. LLM vs. cascade, per language.

Every classifier gets the *anonymized* ticket text (as in production). The cascade is
composed from the baseline and LLM predictions already computed (no extra calls), using
the threshold tuned on the dev split.
"""

import statistics
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sklearn.metrics import f1_score

from triage.classification.routing import TEAM_BY_CATEGORY
from triage.classification.types import Classification, Classifier, ClassifierSource
from triage.data.tickets import TicketRecord
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language, Urgency
from triage.guardrails.pipeline import Anonymizer


@dataclass(frozen=True, slots=True)
class Prediction:
    ticket_id: str
    language: Language
    text: str
    true_intent: Intent
    true_urgency: Urgency
    result: Classification
    latency_ms: float

    @property
    def cost(self) -> Decimal:
        return sum((u.cost_usd or Decimal(0) for u in self.result.usages), Decimal(0))


@dataclass(frozen=True, slots=True)
class Metrics:
    n: int
    intent_accuracy: float
    intent_macro_f1: float
    category_accuracy: float
    team_accuracy: float
    urgency_accuracy: float
    urgency_macro_f1: float
    high_urgency_recall: float
    high_urgency_precision: float
    llm_share: float
    cost_per_1000: Decimal
    latency_p50_ms: float
    latency_p95_ms: float


def anonymize_all(
    anonymizer: Anonymizer, tickets: Sequence[TicketRecord]
) -> list[tuple[TicketRecord, str]]:
    return [(t, anonymizer.anonymize(t.body, Language(t.language)).text) for t in tickets]


async def run_classifier(
    classifier: Classifier, inputs: Sequence[tuple[TicketRecord, str]]
) -> list[Prediction]:
    predictions: list[Prediction] = []
    for ticket, text in inputs:
        language = Language(ticket.language)
        started = time.perf_counter()
        result = await classifier.classify(text, language, ticket_ref=ticket.ticket_id)
        predictions.append(
            Prediction(
                ticket_id=ticket.ticket_id,
                language=language,
                text=text,
                true_intent=ticket.labels.intent,
                true_urgency=ticket.labels.urgency,
                result=result,
                latency_ms=(time.perf_counter() - started) * 1000,
            )
        )
    return predictions


def compose_cascade(
    baseline: Sequence[Prediction],
    llm: Sequence[Prediction],
    *,
    threshold: float,
    baseline_languages: frozenset[Language],
) -> list[Prediction]:
    """What the cascade would have answered, from already computed predictions."""
    combined: list[Prediction] = []
    for local, remote in zip(baseline, llm, strict=True):
        if local.language in baseline_languages and local.result.confidence >= threshold:
            combined.append(local)
        else:  # the cascade ran the baseline first, then the LLM: latencies add up
            combined.append(
                Prediction(
                    remote.ticket_id,
                    remote.language,
                    remote.text,
                    remote.true_intent,
                    remote.true_urgency,
                    remote.result,
                    remote.latency_ms + local.latency_ms,
                )
            )
    return combined


def _percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


def compute_metrics(predictions: Sequence[Prediction]) -> Metrics:
    n = len(predictions)
    if n == 0:
        msg = "No predictions to evaluate"
        raise ValueError(msg)
    true_i = [p.true_intent.value for p in predictions]
    pred_i = [p.result.intent.value for p in predictions]
    true_u = [p.true_urgency.value for p in predictions]
    pred_u = [p.result.urgency.value for p in predictions]
    high_true = [p for p in predictions if p.true_urgency is Urgency.HIGH]
    high_pred = [p for p in predictions if p.result.urgency is Urgency.HIGH]
    cost = sum((p.cost for p in predictions), Decimal(0))
    latencies = [p.latency_ms for p in predictions]
    return Metrics(
        n=n,
        intent_accuracy=sum(a == b for a, b in zip(true_i, pred_i, strict=True)) / n,
        intent_macro_f1=float(f1_score(true_i, pred_i, average="macro", zero_division=0)),
        category_accuracy=sum(
            INTENT_CATEGORY[p.true_intent] is INTENT_CATEGORY[p.result.intent] for p in predictions
        )
        / n,
        team_accuracy=sum(
            TEAM_BY_CATEGORY[INTENT_CATEGORY[p.true_intent]]
            is TEAM_BY_CATEGORY[INTENT_CATEGORY[p.result.intent]]
            for p in predictions
        )
        / n,
        urgency_accuracy=sum(a == b for a, b in zip(true_u, pred_u, strict=True)) / n,
        urgency_macro_f1=float(f1_score(true_u, pred_u, average="macro", zero_division=0)),
        high_urgency_recall=(
            sum(p.result.urgency is Urgency.HIGH for p in high_true) / len(high_true)
            if high_true
            else 0.0
        ),
        high_urgency_precision=(
            sum(p.true_urgency is Urgency.HIGH for p in high_pred) / len(high_pred)
            if high_pred
            else 0.0
        ),
        llm_share=sum(p.result.source is ClassifierSource.LLM for p in predictions) / n,
        cost_per_1000=(cost / n * 1000).quantize(Decimal("0.0001")),
        latency_p50_ms=_percentile(latencies, 50),
        latency_p95_ms=_percentile(latencies, 95),
    )


def render_markdown(
    results: dict[str, dict[str, Metrics]],
    *,
    threshold: float,
    tuning_table: Sequence[tuple[float, float, float]],
    model_info: str,
    errors: Sequence[Prediction],
    max_errors: int = 20,
) -> str:
    """``results[classifier][language or 'all']``."""
    lines = [
        "# Classification evaluation",
        "",
        f"- Generated: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"- Baseline: {model_info}",
        f"- Cascade threshold: {threshold} (tuned on the dev split, see below)",
        "- Input: anonymized ticket text, as in production.",
        "",
    ]
    for scope in ("all", "en", "fr"):
        lines += [
            f"## {'All languages' if scope == 'all' else scope.upper()}",
            "",
            "| Classifier | n | Intent acc. | Intent F1 | Team acc. | Urgency acc. | Urgency F1 "
            "| High recall | High prec. | LLM share | $ / 1,000 tickets | p50 ms | p95 ms |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for name, per_scope in results.items():
            m = per_scope.get(scope)
            if m is None:
                continue
            lines.append(
                f"| {name} | {m.n} | {m.intent_accuracy:.1%} | {m.intent_macro_f1:.3f} "
                f"| {m.team_accuracy:.1%} | {m.urgency_accuracy:.1%} | {m.urgency_macro_f1:.3f} "
                f"| {m.high_urgency_recall:.1%} | {m.high_urgency_precision:.1%} "
                f"| {m.llm_share:.0%} | {m.cost_per_1000} | {m.latency_p50_ms:.0f} "
                f"| {m.latency_p95_ms:.0f} |"
            )
        lines.append("")
    lines += [
        "## Cascade threshold tuning (dev split, baseline only, no LLM calls)",
        "",
        "| Threshold | Coverage (handled locally) | Intent acc. on covered |",
        "|---:|---:|---:|",
        *[f"| {t} | {c:.1%} | {a:.1%} |" for t, c, a in tuning_table],
        "",
        f"## Cascade errors ({len(errors)})",
        "",
        *[
            f"- `{p.ticket_id}` [{p.result.source.value}] expected {p.true_intent.value}/"
            f"{p.true_urgency.value}, got {p.result.intent.value}/{p.result.urgency.value}: "
            f"{p.text[:140]!r}"
            for p in errors[:max_errors]
        ],
    ]
    return "\n".join(lines) + "\n"
