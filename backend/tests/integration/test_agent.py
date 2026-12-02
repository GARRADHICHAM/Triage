"""Order scoping and durable human review against real Postgres."""

from datetime import UTC, datetime

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.unit.agent.test_graph import ALLOW, GROUNDED, _Classifier, _draft, _Orders, _Retriever
from tests.unit.guardrails.test_pipeline import _FakeAnonymizer
from tests.unit.llm.fakes import FakeRouter
from triage.agent.graph import AgentDeps, ReviewDecision
from triage.agent.orders import SqlOrderLookup
from triage.agent.service import AgentService, TicketInput
from triage.config import Settings
from triage.data.commerce import CommerceConfig, generate_commerce
from triage.data.seed import seed_commerce
from triage.db.session import create_session_factory
from triage.domain.taxonomy import Language
from triage.guardrails.pipeline import GuardrailPipeline
from triage.llm.client import LlmClient
from triage.llm.usage import InMemoryUsageRecorder

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)


async def test_order_lookup_is_scoped_to_the_customer(migrated_engine: AsyncEngine) -> None:
    data = generate_commerce(CommerceConfig(seed=3, n_customers=40, n_orders=400))
    await seed_commerce(migrated_engine, data)
    customers = data.customer_by_id()
    mine = data.orders[0]
    owner = customers[mine.customer_id]
    other = next(o for o in data.orders if o.customer_id != mine.customer_id)
    lookup = SqlOrderLookup(create_session_factory(migrated_engine))

    context = await lookup.for_customer(
        owner.customer_ref, [mine.order_number, other.order_number, "ORD-999999"], now=NOW
    )

    numbers = [o.order_number for o in context.orders]
    assert numbers[0] == mine.order_number  # quoted order first
    assert other.order_number not in numbers  # someone else's order is never returned
    assert context.not_found == [other.order_number, "ORD-999999"]
    assert all(
        o.order_number in {x.order_number for x in data.orders if x.customer_id == owner.id}
        for o in context.orders
    )
    assert len(numbers) <= 6
    dumped = context.model_dump_json()
    assert owner.email not in dumped
    assert owner.full_name not in dumped
    assert owner.address_line not in dumped


async def test_review_survives_a_process_restart(db_settings: Settings) -> None:
    def deps(router: FakeRouter) -> AgentDeps:
        llm = LlmClient(router, InMemoryUsageRecorder())
        return AgentDeps(
            guardrails=GuardrailPipeline(_FakeAnonymizer(), llm),
            classifier=_Classifier(),
            retriever=_Retriever(),
            orders=_Orders(),
            llm=llm,
            clock=lambda: NOW,
        )

    ticket = TicketInput("TCK-DURABLE-1", "where is ORD-104135?", Language.EN, "CUS-00001")
    async with AsyncPostgresSaver.from_conn_string(db_settings.psycopg_dsn) as saver:
        await saver.setup()
        first = AgentService.create(deps(FakeRouter([ALLOW, _draft(), GROUNDED])), saver)
        snapshot = await first.start(ticket)
        assert snapshot.awaiting_review

    # A new process: new connection, new graph, nothing in memory.
    async with AsyncPostgresSaver.from_conn_string(db_settings.psycopg_dsn) as saver:
        second = AgentService.create(deps(FakeRouter([GROUNDED])), saver)
        restored = await second.snapshot("TCK-DURABLE-1")
        assert restored.awaiting_review
        assert restored.review_payload is not None
        assert restored.review_payload["draft"].startswith(
            "Hello <PERSON_1>"
        )  # no PII in mapping here

        done = await second.review(
            "TCK-DURABLE-1", ReviewDecision(action="approve", reviewer="agent-2")
        )

    assert done.state["status"] == "sent"
    assert done.state["review"]["reviewer"] == "agent-2"
