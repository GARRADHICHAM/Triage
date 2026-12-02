"""French evaluation tickets: translate English templates, re-link to French customers.

Pipeline per ticket:
1. translate the *template* (text with ``{{Placeholders}}``) with the smart tier;
2. verify the translation kept exactly the same placeholders (else one corrective retry,
   then the ticket is rejected): no personal data or order number is ever invented;
3. fill it with a French-speaking customer and an order of theirs that fits the intent
   (``TicketBuilder.build_translation``), so ground truth stays exact.

Sources come from the *test* split, so French tickets never share a source row with the
English golden set or the training data.
"""

import asyncio
import random
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from triage.data.tickets import TicketBuilder, TicketRecord
from triage.domain.taxonomy import Intent
from triage.llm.client import LlmClient, LlmOutputError
from triage.llm.usage import ModelTier
from triage.logging import get_logger

PROMPT_VERSION = "translate-fr-v1"
_PLACEHOLDER = re.compile(r"\{\{[^{}]+\}\}")

SYSTEM_PROMPT = """\
You translate messages that customers send to an online shop's customer service, from \
English into French as a French customer would naturally write them.

Rules:
- Keep the meaning, the tone and the register (casual, polite, angry...). Informal English \
stays informal French. Do not correct the customer's intent or add information.
- Do not answer the message. Only translate it.
- Every placeholder written between double curly braces, such as {{Order Number}} or \
{{Customer Email}}, must appear in the translation exactly as written, untranslated, \
the same number of times.
- Reply with JSON only: {"translation": "<the French message>"}.
"""

logger = get_logger(__name__)


class Translation(BaseModel):
    translation: str = Field(min_length=1)


def placeholders(text: str) -> Counter[str]:
    return Counter(_PLACEHOLDER.findall(text))


def select_sources(
    tickets: Sequence[TicketRecord], *, per_intent: int, seed: int
) -> list[TicketRecord]:
    """``per_intent`` tickets per intent, deterministic, in original order."""
    by_intent: dict[Intent, list[TicketRecord]] = defaultdict(list)
    for ticket in tickets:
        by_intent[ticket.labels.intent].append(ticket)
    rng = random.Random(seed)
    chosen: set[str] = set()
    for intent in sorted(by_intent):
        pool = by_intent[intent]
        chosen.update(t.ticket_id for t in rng.sample(pool, min(per_intent, len(pool))))
    return [t for t in tickets if t.ticket_id in chosen]


@dataclass(slots=True)
class TranslationReport:
    requested: int = 0
    translated: int = 0
    rejected_placeholders: list[str] = field(default_factory=list)
    rejected_invalid_output: list[str] = field(default_factory=list)
    no_fitting_order: list[str] = field(default_factory=list)


async def translate_template(client: LlmClient, template: str, *, ticket_ref: str) -> str | None:
    """French template with identical placeholders, or None if the model would not comply."""
    expected = placeholders(template)
    messages: list[dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": template},
    ]
    for attempt in (1, 2):
        result = await client.complete_structured(
            ModelTier.SMART,
            messages,
            Translation,
            purpose="dataset_translation",
            ticket_ref=ticket_ref,
        )
        translation = result.value.translation.strip()
        if placeholders(translation) == expected:
            return translation
        logger.warning(
            "translation_placeholder_mismatch",
            ticket_ref=ticket_ref,
            attempt=attempt,
            expected=sorted(expected.elements()),
            got=sorted(placeholders(translation).elements()),
        )
        messages = [
            *messages[:2],
            {"role": "assistant", "content": result.value.model_dump_json()},
            {
                "role": "user",
                "content": "The placeholders changed. Keep exactly these, untranslated: "
                + ", ".join(sorted(expected.elements())),
            },
        ]
    return None


async def build_french_tickets(
    client: LlmClient,
    sources: Sequence[TicketRecord],
    builder: TicketBuilder,
    *,
    concurrency: int = 4,
) -> tuple[list[TicketRecord], TranslationReport]:
    report = TranslationReport(requested=len(sources))
    semaphore = asyncio.Semaphore(concurrency)

    async def translate(ticket: TicketRecord) -> str | None:
        async with semaphore:
            try:
                return await translate_template(
                    client, ticket.template, ticket_ref=ticket.ticket_id
                )
            except LlmOutputError:
                report.rejected_invalid_output.append(ticket.ticket_id)
                return None

    templates = await asyncio.gather(*(translate(t) for t in sources))

    # Materialise sequentially, in source order: deterministic customer/order picks.
    tickets: list[TicketRecord] = []
    for source, template in zip(sources, templates, strict=True):
        if template is None:
            if source.ticket_id not in report.rejected_invalid_output:
                report.rejected_placeholders.append(source.ticket_id)
            continue
        ticket = builder.build_translation(source, template, f"TCK-FR-{len(tickets) + 1:06d}")
        if ticket is None:
            report.no_fitting_order.append(source.ticket_id)
            continue
        tickets.append(ticket)
    report.translated = len(tickets)
    return tickets, report
