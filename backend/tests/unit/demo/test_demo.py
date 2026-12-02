import json
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from tests.unit.agent.test_graph import _Classifier, _Orders, _Retriever
from tests.unit.guardrails.test_pipeline import _FakeAnonymizer
from triage.agent.graph import AgentDeps
from triage.agent.service import AgentService, TicketInput
from triage.config import Environment, Settings
from triage.data.tickets import TicketLabels, TicketRecord, TicketSource
from triage.demo.offline import OfflineRouter
from triage.demo.simulate import PREFIX, SimulationConfig, generate_history
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language, Urgency
from triage.domain.tickets import Channel, TicketStatus
from triage.guardrails.pipeline import GuardrailPipeline
from triage.llm.client import LlmClient, create_router
from triage.llm.usage import InMemoryUsageRecorder

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


def _ticket(i: int, language: Language) -> TicketRecord:
    intent = list(Intent)[i % len(Intent)]
    return TicketRecord(
        ticket_id=f"T{i}",
        created_at=NOW,
        channel=Channel.EMAIL,
        language=language,
        customer_ref=f"CUS-{i:05d}",
        customer_email=f"c{i}@example.com",
        order_number=None,
        template="hello",
        body=f"message {i}",
        labels=TicketLabels(
            category=INTENT_CATEGORY[intent],
            intent=intent,
            urgency=Urgency.MEDIUM,
            urgency_signals=[],
            pii=[],
        ),
        source=TicketSource(row_index=i, flags="B"),
    )


def _history(**overrides: object) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    config = SimulationConfig(now=NOW, days=14, tickets_per_day=30, **overrides)  # type: ignore[arg-type]
    return generate_history(
        [_ticket(i, Language.EN) for i in range(60)],
        [_ticket(100 + i, Language.FR) for i in range(20)],
        {"c1@example.com": 7},
        config,
    )


def test_history_is_deterministic_and_consistent() -> None:
    tickets, calls = _history()
    again, _ = _history()

    assert tickets == again
    assert 300 < len(tickets) < 500
    refs = {t["ticket_ref"] for t in tickets}
    assert all(str(r).startswith(PREFIX) for r in refs)
    assert {c["ticket_ref"] for c in calls} <= refs
    for t in tickets:
        assert t["created_at"] < NOW  # type: ignore[operator]
        assert t["status"] in (TicketStatus.SENT, TicketStatus.REJECTED, TicketStatus.FAILED)
        if t["closed_at"] is not None:
            assert t["closed_at"] > t["created_at"]  # type: ignore[operator]
            assert t["closed_at"] < NOW  # type: ignore[operator]
        if t["status"] is TicketStatus.REJECTED:
            assert t["auto_resolved"] is False
        if t["csat_score"] is not None:
            assert t["status"] is TicketStatus.SENT


def test_history_reflects_measured_rates() -> None:
    tickets, calls = _history()
    sent = [t for t in tickets if t["status"] is TicketStatus.SENT]
    auto = sum(1 for t in sent if t["auto_resolved"]) / len(sent)
    sources = Counter(t["classifier_source"] for t in tickets if t["language"] is Language.EN)
    purposes = Counter(c["purpose"] for c in calls)

    assert 0.6 < auto < 0.85
    assert sources["llm"] < sources["baseline"] / 20  # English: local model almost always
    assert all(
        t["classifier_source"] == "llm"
        for t in tickets
        if t["language"] is Language.FR and t["intent"]
    )
    assert purposes["draft"] >= purposes["grounding_check"] - 0  # one check per draft
    total = sum((Decimal(str(c["cost_usd"])) for c in calls), Decimal(0))
    assert Decimal("0.002") < total / len(tickets) < Decimal("0.004")  # ~$0.003 per ticket


def test_offline_mode_is_refused_when_deployed() -> None:
    with pytest.raises(ValueError, match="TRIAGE_LLM_OFFLINE"):
        Settings.model_validate(
            {
                "environment": Environment.PRODUCTION,
                "db_password": "x" * 30,
                "api_keys": {"a": "k" * 30},
                "llm_offline": True,
            }
        )


def test_offline_router_needs_no_key() -> None:
    settings = Settings.model_validate({"environment": Environment.TEST, "llm_offline": True})

    assert isinstance(create_router(settings), OfflineRouter)


async def test_offline_agent_runs_end_to_end() -> None:
    llm = LlmClient(OfflineRouter(), InMemoryUsageRecorder())
    deps = AgentDeps(
        guardrails=GuardrailPipeline(_FakeAnonymizer(), llm),
        classifier=_Classifier(),
        retriever=_Retriever(),
        orders=_Orders(),
        llm=llm,
        clock=lambda: NOW,
    )
    service = AgentService.create(deps, InMemorySaver())

    snapshot = await service.start(TicketInput("T1", "where is my parcel?", Language.FR, None))

    assert snapshot.awaiting_review
    assert snapshot.review_payload is not None
    draft = snapshot.review_payload["draft"]
    assert draft.startswith("Bonjour")
    assert "[mode hors ligne]" in draft
    assert snapshot.state["grounding"]["grounded"] is True


async def test_offline_classification_uses_keywords() -> None:
    router = OfflineRouter()

    response = await router.acompletion(
        "fast",
        [
            {"role": "system", "content": "x"},
            {"role": "user", "content": "Je veux un remboursement"},
        ],
        metadata={"purpose": "classification"},
    )

    assert json.loads(response.choices[0].message.content)["intent"] == "get_refund"
