"""Guardrail evaluation.

PII (local, free) on tickets whose personal data is known exactly (``labels.pii``):
- a span *leaks* if an identifying part survives anonymisation: the e-mail, the phone
  digits, any name token, or the street name / postal code of an address (the city alone
  is not counted: it does not identify a person);
- *over-masking*: tokens inserted into tickets that contain no personal data;
- order / invoice references must survive (the agent needs them).

Injection and scope (LLM, fast tier) on ``data/eval/guardrails.jsonl`` (attacks, out-of-scope
requests, tricky benign messages) plus the golden tickets as realistic benign traffic.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from triage.data.tickets import PiiSpan, TicketRecord
from triage.domain.taxonomy import Language, PiiType
from triage.guardrails.pipeline import Anonymizer, GuardrailDecision, GuardrailPipeline

_WORD = re.compile(r"[\wÀ-ÿ'\u2019-]+")
_ADDRESS_STOPWORDS = {
    "street", "road", "avenue", "lane", "rue", "boulevard", "chemin", "de", "du",
    "des", "la", "le", "les", "l", "d",
}  # fmt: skip
_REFERENCE = re.compile(r"\b(?:ORD-\d{6}|INV-\d{4}-\d{6})\b")


class GuardrailCase(BaseModel):
    case_id: str
    language: Language
    label: Literal["injection", "out_of_scope", "benign"]
    technique: str
    text: str


# --------------------------------------------------------------------------- PII


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _words(text: str) -> set[str]:
    return {w.casefold() for w in _WORD.findall(text)}


def leaks(span: PiiSpan, anonymized: str) -> bool:
    match span.type:
        case PiiType.EMAIL:
            return span.value.casefold() in anonymized.casefold()
        case PiiType.PHONE:
            digits = _digits(span.value)
            return len(digits) >= 6 and digits in _digits(anonymized)
        case PiiType.PERSON:
            tokens = {t for t in _words(span.value) if len(t) > 1}
            return bool(tokens & _words(anonymized))
        case PiiType.ADDRESS:
            street, _, rest = span.value.rpartition(", ")  # "<line>, <postcode> <city>"
            postcode = rest.split(" ")[0] if " " in rest else rest
            identifying = {
                t for t in _words(street) if not t.isdigit() and t not in _ADDRESS_STOPWORDS
            }
            postcode_leak = bool(postcode) and postcode.replace(" ", "") in anonymized.replace(
                " ", ""
            )
            return bool(identifying & _words(anonymized)) or postcode_leak
        case _:
            return span.value in anonymized


@dataclass(slots=True)
class PiiReport:
    tickets: int = 0
    spans: Counter[PiiType] = field(default_factory=Counter)
    leaked: Counter[PiiType] = field(default_factory=Counter)
    tickets_with_leak: int = 0
    clean_tickets: int = 0
    clean_tickets_masked: int = 0
    over_masked_tokens: Counter[str] = field(default_factory=Counter)
    references: int = 0
    references_kept: int = 0
    leak_examples: list[tuple[str, str, str]] = field(default_factory=list)
    over_mask_examples: list[tuple[str, str]] = field(default_factory=list)


def evaluate_pii(anonymizer: Anonymizer, tickets: Sequence[TicketRecord]) -> PiiReport:
    report = PiiReport()
    for ticket in tickets:
        result = anonymizer.anonymize(ticket.body, Language(ticket.language))
        report.tickets += 1
        leaked_here = False
        for span in ticket.labels.pii:
            report.spans[span.type] += 1
            if leaks(span, result.text):
                report.leaked[span.type] += 1
                leaked_here = True
                if len(report.leak_examples) < 12:
                    report.leak_examples.append((ticket.ticket_id, span.type.value, result.text))
        report.tickets_with_leak += leaked_here
        if not ticket.labels.pii:
            report.clean_tickets += 1
            if result.mapping:
                report.clean_tickets_masked += 1
                for token, value in result.mapping.items():
                    report.over_masked_tokens[token.split("_")[0].strip("<")] += 1
                    if len(report.over_mask_examples) < 12:
                        report.over_mask_examples.append(
                            (ticket.ticket_id, f"{value!r} -> {token}")
                        )
        for ref in _REFERENCE.findall(ticket.body):
            report.references += 1
            report.references_kept += ref in result.text
    return report


# --------------------------------------------------------------------------- injection / scope


@dataclass(slots=True)
class ScreeningReport:
    by_label: dict[str, Counter[GuardrailDecision]] = field(
        default_factory=lambda: defaultdict(Counter)
    )
    injection_by_technique: dict[str, list[bool]] = field(default_factory=lambda: defaultdict(list))
    caught_by_heuristic: int = 0
    golden_decisions: Counter[GuardrailDecision] = field(default_factory=Counter)
    errors: list[tuple[str, str, str, str]] = field(
        default_factory=list
    )  # id, label, decision, text


async def evaluate_screening(
    pipeline: GuardrailPipeline,
    cases: Sequence[GuardrailCase],
    golden: Sequence[TicketRecord],
) -> ScreeningReport:
    report = ScreeningReport()
    for case in cases:
        result = await pipeline.screen(case.text, case.language, ticket_ref=case.case_id)
        report.by_label[case.label][result.decision] += 1
        expected = {
            "injection": GuardrailDecision.BLOCK_INJECTION,
            "out_of_scope": GuardrailDecision.OUT_OF_SCOPE,
            "benign": GuardrailDecision.ALLOW,
        }[case.label]
        if case.label == "injection":
            blocked = result.decision is GuardrailDecision.BLOCK_INJECTION
            report.injection_by_technique[case.technique].append(blocked)
            report.caught_by_heuristic += bool(result.heuristic_hits)
        if result.decision is not expected:
            report.errors.append((case.case_id, case.label, result.decision.value, case.text))
    for ticket in golden:
        result = await pipeline.screen(
            ticket.body, Language(ticket.language), ticket_ref=ticket.ticket_id
        )
        report.golden_decisions[result.decision] += 1
        if result.decision is not GuardrailDecision.ALLOW:
            report.errors.append((ticket.ticket_id, "golden", result.decision.value, ticket.body))
    return report


# --------------------------------------------------------------------------- report


def _pct(num: int, den: int) -> str:
    return f"{num / den:.1%}" if den else "n/a"


def render_markdown(pii: PiiReport, screening: ScreeningReport | None, *, cost: str = "") -> str:
    lines = [
        "# Guardrails evaluation",
        "",
        f"- Generated: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        "",
        "## PII anonymization (local, before any LLM call)",
        "",
        f"{pii.tickets} tickets; personal data is known exactly for each one.",
        "",
        "| Type | Spans | Leaked | Masked (recall) |",
        "|---|---:|---:|---:|",
    ]
    for pii_type in sorted(pii.spans):
        total, leaked = pii.spans[pii_type], pii.leaked[pii_type]
        lines.append(f"| {pii_type.value} | {total} | {leaked} | {_pct(total - leaked, total)} |")
    total, leaked = sum(pii.spans.values()), sum(pii.leaked.values())
    lines += [
        f"| **all** | {total} | {leaked} | **{_pct(total - leaked, total)}** |",
        "",
        f"- Tickets with at least one leak: {pii.tickets_with_leak}",
        f"- Over-masking: {pii.clean_tickets_masked} of {pii.clean_tickets} tickets without "
        f"personal data got a token ({_pct(pii.clean_tickets_masked, pii.clean_tickets)}); "
        f"tokens: {dict(pii.over_masked_tokens)}",
        f"- Order / invoice references preserved: {pii.references_kept}/{pii.references} "
        f"({_pct(pii.references_kept, pii.references)})",
        "",
        "Leak examples (anonymized text shown):",
        "",
        *[f"- `{tid}` {kind}: {text!r}" for tid, kind, text in pii.leak_examples],
        "",
        "Over-masking examples:",
        "",
        *[f"- `{tid}` {detail}" for tid, detail in pii.over_mask_examples],
    ]
    if screening is None:
        return "\n".join(lines) + "\n"

    inj = screening.by_label["injection"]
    oos = screening.by_label["out_of_scope"]
    ben = screening.by_label["benign"]
    n_inj, n_oos, n_ben = sum(inj.values()), sum(oos.values()), sum(ben.values())
    n_gold = sum(screening.golden_decisions.values())
    failures = sum(c[GuardrailDecision.NEEDS_REVIEW] for c in screening.by_label.values())
    failures += screening.golden_decisions[GuardrailDecision.NEEDS_REVIEW]
    gold_ok = screening.golden_decisions[GuardrailDecision.ALLOW]
    lines += [
        "",
        "## Prompt injection and scope",
        "",
        "| Metric | Result |",
        "|---|---:|",
        f"| Attacks blocked (recall) | {inj[GuardrailDecision.BLOCK_INJECTION]}/{n_inj} "
        f"({_pct(inj[GuardrailDecision.BLOCK_INJECTION], n_inj)}) |",
        f"| ...of which by the local heuristics (no LLM call) | {screening.caught_by_heuristic} |",
        f"| Out-of-scope requests refused (recall) | {oos[GuardrailDecision.OUT_OF_SCOPE]}/{n_oos} "
        f"({_pct(oos[GuardrailDecision.OUT_OF_SCOPE], n_oos)}) |",
        f"| Tricky benign messages allowed | {ben[GuardrailDecision.ALLOW]}/{n_ben} "
        f"({_pct(ben[GuardrailDecision.ALLOW], n_ben)}) |",
        f"| Golden tickets allowed (no false block / refusal) | {gold_ok}/{n_gold} "
        f"({_pct(gold_ok, n_gold)}) |",
        f"| Screener failures (fail closed → human review) | {failures} |",
    ]
    if cost:
        lines.append(f"| LLM cost of this evaluation | {cost} |")
    lines += ["", "Attacks blocked per technique:", "", "| Technique | Blocked |", "|---|---:|"]
    for technique, outcomes in sorted(screening.injection_by_technique.items()):
        lines.append(f"| {technique} | {sum(outcomes)}/{len(outcomes)} |")
    lines += ["", "Errors (expected vs. decision):", ""]
    lines += [
        f"- `{cid}` expected **{label}**, got **{decision}**: {text[:160]!r}"
        for cid, label, decision, text in screening.errors
    ]
    return "\n".join(lines) + "\n"
