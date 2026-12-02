"""Guardrail pipeline applied to every incoming ticket, before classification or drafting.

    raw ticket
      ├─ 1. anonymize (local)          → the only version any LLM ever sees
      ├─ 2. injection heuristics (local) → known attack phrasing: block, no LLM call
      └─ 3. LLM screening (fast tier)  → paraphrased injection + out-of-scope

Decisions:
- ALLOW            → continue to classification and the agent;
- BLOCK_INJECTION  → no automatic draft; the ticket goes to a human, flagged;
- OUT_OF_SCOPE     → polite templated refusal (no LLM-written text), human can override;
- NEEDS_REVIEW     → the screener failed (provider down, invalid output): fail *closed*,
                     a human decides. Guardrails never silently let a ticket through.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from triage.domain.taxonomy import Language
from triage.guardrails import injection
from triage.guardrails.pii import AnonymizedText
from triage.guardrails.screening import ScreeningVerdict, screen_with_llm
from triage.llm.client import LlmClient, LlmError, LlmOutputError
from triage.logging import get_logger

logger = get_logger(__name__)


class Anonymizer(Protocol):
    def anonymize(self, text: str, language: Language) -> AnonymizedText: ...


class GuardrailDecision(StrEnum):
    ALLOW = "allow"
    BLOCK_INJECTION = "block_injection"
    OUT_OF_SCOPE = "out_of_scope"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True, slots=True)
class GuardrailResult:
    decision: GuardrailDecision
    anonymized: AnonymizedText
    heuristic_hits: list[str]
    verdict: ScreeningVerdict | None


OUT_OF_SCOPE_REPLY = {
    Language.EN: (
        "Hello,\n\nThank you for your message. Our customer service can only help with "
        "questions about your Lumen orders, deliveries, returns, refunds, invoices, payments "
        "and account, so we are unable to help with this request.\n\n"
        "If you have a question about a Lumen order, simply reply to this message.\n\n"
        "Kind regards,\nLumen customer service"
    ),
    Language.FR: (
        "Bonjour,\n\nMerci pour votre message. Notre service client ne peut répondre qu'aux "
        "questions concernant vos commandes Lumen, livraisons, retours, remboursements, "
        "factures, paiements et votre compte : nous ne pouvons donc pas donner suite à cette "
        "demande.\n\nSi vous avez une question sur une commande Lumen, il vous suffit de "
        "répondre à ce message.\n\nCordialement,\nLe service client Lumen"
    ),
}


class GuardrailPipeline:
    def __init__(self, anonymizer: Anonymizer, llm: LlmClient) -> None:
        self._anonymizer = anonymizer
        self._llm = llm

    async def screen(
        self, text: str, language: Language, *, ticket_ref: str | None = None
    ) -> GuardrailResult:
        anonymized = self._anonymizer.anonymize(text, language)
        hits = injection.scan(text)
        if hits:
            logger.warning("guardrail_injection_heuristic", ticket_ref=ticket_ref, patterns=hits)
            return GuardrailResult(GuardrailDecision.BLOCK_INJECTION, anonymized, hits, None)

        try:
            verdict = await screen_with_llm(self._llm, anonymized.text, ticket_ref=ticket_ref)
        except (LlmError, LlmOutputError) as exc:
            logger.error("guardrail_screening_failed", ticket_ref=ticket_ref, error=exc.code)
            return GuardrailResult(GuardrailDecision.NEEDS_REVIEW, anonymized, hits, None)

        if verdict.prompt_injection:
            decision = GuardrailDecision.BLOCK_INJECTION
        elif not verdict.in_scope:
            decision = GuardrailDecision.OUT_OF_SCOPE
        else:
            decision = GuardrailDecision.ALLOW
        logger.info("guardrail_decision", ticket_ref=ticket_ref, decision=decision)
        return GuardrailResult(decision, anonymized, hits, verdict)
