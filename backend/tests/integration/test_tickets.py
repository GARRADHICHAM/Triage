"""Tickets, queue, worker flow, metrics and the HTTP API against real Postgres.

The agent is the real LangGraph graph with scripted LLM replies (no network).
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx2
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.conftest import TEST_API_KEY
from tests.unit.agent.test_graph import ALLOW, GROUNDED, _Classifier, _draft, _Orders, _Retriever
from tests.unit.guardrails.test_pipeline import _FakeAnonymizer
from tests.unit.llm.fakes import FakeRouter
from triage.agent.graph import AgentDeps, ReviewDecision
from triage.agent.service import AgentService, AgentSnapshot, TicketInput
from triage.api.app import create_app
from triage.config import Settings
from triage.data.commerce import CommerceConfig, CommerceData, generate_commerce
from triage.data.seed import seed_commerce
from triage.db.models import LlmCallRow, TicketRow
from triage.db.session import create_session_factory
from triage.domain.taxonomy import Language
from triage.domain.tickets import Channel, TicketStatus
from triage.errors import ConflictError
from triage.guardrails.pipeline import GuardrailPipeline
from triage.llm.client import LlmClient
from triage.llm.usage import DbUsageRecorder
from triage.tickets import metrics
from triage.tickets.repository import TicketRepository
from triage.tickets.service import NewTicket, TicketService

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


def _scripted_llm(messages: list[dict[str, str]]) -> str:
    """Answer each pipeline step according to its system prompt."""
    system = messages[0]["content"]
    if "security and scope filter" in system:
        return ALLOW
    if "You draft replies" in system:
        return _draft()
    return GROUNDED


class _Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(scope="module")
def commerce() -> CommerceData:
    return generate_commerce(CommerceConfig(seed=5, n_customers=30, n_orders=200))


@pytest.fixture
async def sessions(
    migrated_engine: AsyncEngine, commerce: CommerceData
) -> async_sessionmaker[AsyncSession]:
    factory = create_session_factory(migrated_engine)
    async with factory.begin() as session:
        await session.execute(delete(TicketRow))
        await session.execute(delete(LlmCallRow))
    await seed_commerce(migrated_engine, commerce)
    return factory


def _service(
    sessions: async_sessionmaker[AsyncSession], clock: _Clock, router: FakeRouter | None = None
) -> TicketService:
    llm = LlmClient(router or FakeRouter([_scripted_llm]), DbUsageRecorder(sessions))
    deps = AgentDeps(
        guardrails=GuardrailPipeline(_FakeAnonymizer(), llm),
        classifier=_Classifier(),
        retriever=_Retriever(),
        orders=_Orders(),
        llm=llm,
        clock=clock,
    )
    return TicketService(
        TicketRepository(sessions), AgentService.create(deps, InMemorySaver()), clock
    )


# --------------------------------------------------------------------------- repository / queue


async def test_create_links_customer_detects_language_and_is_idempotent(
    sessions: async_sessionmaker[AsyncSession], commerce: CommerceData
) -> None:
    service = _service(sessions, _Clock())
    customer = commerce.customers[0]

    first, created = await service.submit(
        NewTicket(
            Channel.EMAIL,
            customer.email.upper(),
            "Bonjour, où est ma commande ?",
            idempotency_key="k-1",
        )
    )
    again, created_again = await service.submit(
        NewTicket(
            Channel.EMAIL, customer.email, "Bonjour, où est ma commande ?", idempotency_key="k-1"
        )
    )
    stranger, _ = await service.submit(
        NewTicket(Channel.CHAT, "nobody@example.com", "where is my parcel")
    )

    assert created
    assert not created_again
    assert again.row.ticket_ref == first.row.ticket_ref
    assert first.customer_ref == customer.customer_ref
    assert first.row.language is Language.FR
    assert first.row.status is TicketStatus.QUEUED
    assert stranger.customer_ref is None
    assert stranger.row.language is Language.EN


async def test_concurrent_workers_never_claim_the_same_ticket(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    repo = TicketRepository(sessions)
    for i in range(5):
        await repo.create(
            channel=Channel.EMAIL,
            language=Language.EN,
            sender_email=f"c{i}@example.com",
            body="hi",
            now=NOW,
        )

    claims = await asyncio.gather(
        *(
            repo.claim_next(f"w{i}", now=NOW, visibility_timeout=timedelta(minutes=10))
            for i in range(10)
        )
    )

    refs = [c.row.ticket_ref for c in claims if c is not None]
    assert len(refs) == len(set(refs)) == 5
    assert all(c.row.status is TicketStatus.PROCESSING and c.row.attempts == 1 for c in claims if c)


async def test_stale_lock_is_reclaimed_after_visibility_timeout(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    repo = TicketRepository(sessions)
    ticket, _ = await repo.create(
        channel=Channel.EMAIL,
        language=Language.EN,
        sender_email="a@example.com",
        body="hi",
        now=NOW,
    )
    timeout = timedelta(minutes=10)

    first = await repo.claim_next("dead-worker", now=NOW, visibility_timeout=timeout)
    too_early = await repo.claim_next(
        "w2", now=NOW + timedelta(minutes=5), visibility_timeout=timeout
    )
    reclaimed = await repo.claim_next(
        "w2", now=NOW + timedelta(minutes=11), visibility_timeout=timeout
    )

    assert first is not None
    assert too_early is None
    assert reclaimed is not None
    assert reclaimed.row.ticket_ref == ticket.row.ticket_ref
    assert (reclaimed.row.locked_by, reclaimed.row.attempts) == ("w2", 2)


# --------------------------------------------------------------------------- service flow


async def test_full_lifecycle_and_metrics(
    sessions: async_sessionmaker[AsyncSession],
    commerce: CommerceData,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("triage.llm.client.litellm.completion_cost", lambda **_: 0.001)
    clock = _Clock()
    service = _service(sessions, clock)
    ticket, _ = await service.submit(
        NewTicket(Channel.EMAIL, commerce.customers[0].email, "Jane Doe: where is ORD-104135?")
    )

    processed = await service.process_next("w1")
    assert processed is not None
    assert processed.row.status is TicketStatus.AWAITING_REVIEW
    assert (processed.row.intent, processed.row.team, processed.row.priority) == (
        "track_order",
        "orders_delivery",
        "p1",
    )
    assert processed.row.guardrail_decision == "allow"
    assert processed.row.locked_by is None
    detail = await service.get(ticket.row.ticket_ref)
    assert detail.review_payload is not None
    assert detail.review_payload["draft"].startswith("Hello Jane Doe")
    assert await service.process_next("w1") is None  # queue empty

    clock.now = NOW + timedelta(minutes=30)
    sent = await service.review(
        ticket.row.ticket_ref, ReviewDecision(action="approve", reviewer="ana")
    )
    assert sent.row.status is TicketStatus.SENT
    assert sent.row.auto_resolved is True
    assert sent.row.reviewed_by == "ana"
    assert sent.row.final_reply is not None
    assert sent.row.final_reply.startswith("Hello Jane Doe")
    with pytest.raises(ConflictError):
        await service.review(
            ticket.row.ticket_ref, ReviewDecision(action="approve", reviewer="ana")
        )

    rated = await service.feedback(ticket.row.ticket_ref, 4, "quick answer")
    assert rated.row.csat_score == 4
    with pytest.raises(ConflictError, match="already"):
        await service.feedback(ticket.row.ticket_ref, 5, None)

    async with sessions() as session:
        summary = await metrics.summary(session, NOW - timedelta(days=1), NOW + timedelta(days=1))
        daily = await metrics.daily(session, NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert (summary.tickets, summary.sent, summary.auto_resolved) == (1, 1, 1)
    assert summary.auto_resolution_rate == 1.0
    assert summary.response_time_p50_s == pytest.approx(30 * 60)
    assert summary.csat_avg == 4.0
    assert summary.by_team == {"orders_delivery": 1}
    # screening + draft + grounding, each recorded in llm_calls with the ticket reference
    assert summary.cost_total_usd == Decimal("0.003")
    assert summary.cost_per_ticket_avg_usd == Decimal("0.003")
    assert len(daily) == 1
    assert daily[0].received == 1


async def test_agent_failures_are_retried_with_backoff_then_failed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    clock = _Clock()
    service = _service(sessions, clock, FakeRouter([TimeoutError("provider down")]))
    await service.submit(NewTicket(Channel.EMAIL, "x@example.com", "where is my order"))

    first = await service.process_next("w1")  # screening fails closed -> human review, not an error
    assert first is not None
    assert first.row.status is TicketStatus.AWAITING_REVIEW
    assert first.row.team == "trust_safety"

    class _Broken:
        async def run(self, ticket: TicketInput) -> AgentSnapshot:
            raise RuntimeError("database hiccup")

    broken = TicketService(TicketRepository(sessions), _Broken(), clock, max_attempts=2)  # type: ignore[arg-type]
    await broken.submit(NewTicket(Channel.EMAIL, "y@example.com", "hello"))
    retried = await broken.process_next("w1")
    assert retried is not None
    assert retried.row.status is TicketStatus.QUEUED
    assert retried.row.available_at == NOW + timedelta(seconds=10)
    assert retried.row.last_error == "RuntimeError: database hiccup"
    assert await broken.process_next("w1") is None  # not due yet
    clock.now = NOW + timedelta(seconds=11)
    failed = await broken.process_next("w1")
    assert failed is not None
    assert failed.row.status is TicketStatus.FAILED
    assert failed.row.attempts == 2


# --------------------------------------------------------------------------- HTTP API


@pytest.fixture
async def api(
    sessions: async_sessionmaker[AsyncSession], migrated_engine: AsyncEngine, settings: Settings
) -> AsyncIterator[tuple[httpx2.AsyncClient, TicketService]]:
    service = _service(sessions, _Clock())
    app = create_app(settings)
    app.state.engine = migrated_engine  # no lifespan with ASGITransport: wire state directly
    app.state.ticket_service = service
    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(
        transport=transport, base_url="http://test", headers={"X-API-Key": TEST_API_KEY}
    ) as client:
        yield client, service


async def test_api_end_to_end(
    api: tuple[httpx2.AsyncClient, TicketService], commerce: CommerceData
) -> None:
    client, service = api
    body = {"sender_email": commerce.customers[1].email, "body": "Jane Doe: where is ORD-104135?"}

    unauthorized = await client.post("/v1/tickets", json=body, headers={"X-API-Key": "wrong"})
    assert unauthorized.status_code == 401

    created = await client.post("/v1/tickets", json=body, headers={"Idempotency-Key": "req-1"})
    duplicate = await client.post("/v1/tickets", json=body, headers={"Idempotency-Key": "req-1"})
    assert created.status_code == 202
    assert duplicate.status_code == 200
    ref = created.json()["ticket_ref"]
    assert duplicate.json()["ticket_ref"] == ref
    assert created.json()["status"] == "queued"

    await service.process_next("w1")

    queue = await client.get("/v1/tickets", params={"status": "awaiting_review"})
    assert [t["ticket_ref"] for t in queue.json()["items"]] == [ref]
    detail = (await client.get(f"/v1/tickets/{ref}")).json()
    assert detail["review"]["draft"].startswith("Hello Jane Doe")
    assert detail["team"] == "orders_delivery"

    bad_edit = await client.post(
        f"/v1/tickets/{ref}/review", json={"action": "edit", "reviewer": "ana"}
    )
    assert bad_edit.status_code == 422
    assert bad_edit.json()["code"] == "invalid_input"

    reviewed = await client.post(
        f"/v1/tickets/{ref}/review",
        json={"action": "edit", "reviewer": "ana", "reply": "Hi Jane, on its way!"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "sent"
    assert reviewed.json()["final_reply"] == "Hi Jane, on its way!"
    assert reviewed.json()["auto_resolved"] is False
    assert reviewed.json()["review"] is None

    feedback = await client.post(f"/v1/tickets/{ref}/feedback", json={"score": 5})
    assert feedback.json()["csat_score"] == 5

    summary = await client.get(
        "/v1/metrics/summary",
        params={"start": "2026-11-29T00:00:00Z", "end": "2026-12-01T00:00:00Z"},
    )
    assert summary.status_code == 200
    data = summary.json()
    assert (data["tickets"], data["sent"], data["auto_resolved"], data["csat_avg"]) == (
        1,
        1,
        0,
        5.0,
    )
    daily = await client.get(
        "/v1/metrics/daily", params={"start": "2026-11-29T00:00:00Z", "end": "2026-12-01T00:00:00Z"}
    )
    assert daily.json()[0]["received"] == 1

    missing = await client.get("/v1/tickets/TKT-NOPE")
    assert missing.status_code == 404


async def test_metrics_validate_the_window(api: tuple[httpx2.AsyncClient, TicketService]) -> None:
    client, _ = api

    reversed_ = await client.get(
        "/v1/metrics/summary",
        params={"start": "2026-12-01T00:00:00Z", "end": "2026-11-01T00:00:00Z"},
    )
    naive = await client.get(
        "/v1/metrics/summary", params={"start": "2026-11-01T00:00:00", "end": "2026-12-01T00:00:00"}
    )

    assert reversed_.status_code == 422
    assert naive.status_code == 422
