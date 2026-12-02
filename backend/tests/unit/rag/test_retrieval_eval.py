from collections.abc import Sequence
from datetime import UTC, datetime

from triage.data.tickets import TicketLabels, TicketRecord, TicketSource
from triage.domain.taxonomy import Category, Intent, Language, Urgency
from triage.domain.tickets import Channel
from triage.evaluation.retrieval import (
    evaluate_retrieval,
    first_relevant_rank,
    relevance_from_kb,
    render_markdown,
    unique_docs,
)
from triage.rag.documents import KbDocument
from triage.rag.embeddings import HashingEmbedder
from triage.rag.retrieval import RetrievedChunk, SearchMode


def _ticket(ticket_id: str, intent: Intent, body: str) -> TicketRecord:
    return TicketRecord(
        ticket_id=ticket_id,
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        channel=Channel.EMAIL,
        language=Language.EN,
        customer_ref="CUS-00001",
        customer_email="a@example.com",
        order_number=None,
        template=body,
        body=body,
        labels=TicketLabels(
            category=Category.REFUND,
            intent=intent,
            urgency=Urgency.LOW,
            urgency_signals=[],
            pii=[],
        ),
        source=TicketSource(row_index=0, flags="B"),
        reference_response="",
    )


class _ScriptedRetriever:
    """Returns pre-defined document rankings per (query, mode)."""

    def __init__(self, rankings: dict[tuple[str, SearchMode], list[str]]) -> None:
        self.rankings = rankings

    async def search(
        self,
        query: str,
        *,
        language: Language,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        query_vector: Sequence[float] | None = None,
    ) -> list[RetrievedChunk]:
        assert query_vector is not None  # queries are embedded once, up front
        return [
            RetrievedChunk(i, doc, doc, doc, "", 1.0 / (i + 1), None, None)
            for i, doc in enumerate(self.rankings[(query, mode)])
        ]


def test_helpers() -> None:
    assert unique_docs(["a", "b", "a", "c", "b"]) == ["a", "b", "c"]
    assert first_relevant_rank(["x", "y", "z"], {"z", "q"}) == 3
    assert first_relevant_rank(["x"], {"q"}) is None


def test_relevance_from_kb() -> None:
    docs = [
        KbDocument(
            doc_id="refunds",
            language=Language.EN,
            title="R",
            intents=(Intent.GET_REFUND, Intent.TRACK_REFUND),
            body="b",
            source_path="p",
        ),
        KbDocument(
            doc_id="returns",
            language=Language.EN,
            title="R",
            intents=(Intent.GET_REFUND,),
            body="b",
            source_path="p",
        ),
    ]

    assert relevance_from_kb(docs) == {
        Intent.GET_REFUND: {"refunds", "returns"},
        Intent.TRACK_REFUND: {"refunds"},
    }


async def test_evaluate_retrieval_metrics_and_report() -> None:
    tickets = [
        _ticket("T1", Intent.GET_REFUND, "refund please"),
        _ticket("T2", Intent.TRACK_REFUND, "where is my refund"),
    ]
    relevant = {Intent.GET_REFUND: {"refunds"}, Intent.TRACK_REFUND: {"refunds"}}
    rankings = {}
    for mode in SearchMode:
        rankings[("refund please", mode)] = ["refunds", "returns"]  # rank 1
        # chunks of the same document count once: "refunds" is the 4th *document*
        rankings[("where is my refund", mode)] = ["a", "a", "b", "c", "refunds"]

    report = await evaluate_retrieval(
        _ScriptedRetriever(rankings), HashingEmbedder(), tickets, relevant
    )

    hybrid = next(r for r in report.results if r.mode is SearchMode.HYBRID)
    assert hybrid.hits == {1: 0.5, 3: 0.5, 5: 1.0}
    assert hybrid.mrr == (1 + 1 / 4) / 2
    assert [m.ticket_id for m in report.hybrid_misses] == ["T2"]
    assert report.per_intent_hybrid_hit3 == {Intent.GET_REFUND: 1.0, Intent.TRACK_REFUND: 0.0}

    markdown = render_markdown(report, dataset="test")
    assert "| hybrid | 2 | 50.0% | 50.0% | 100.0% | 0.625 |" in markdown
    assert "`T2` **track_refund**" in markdown


def test_weighted_rrf_fusion() -> None:
    from triage.rag.embeddings import HashingEmbedder as _Embedder
    from triage.rag.retrieval import HybridRetriever

    def fuse(weight: float) -> dict[int, float]:
        retriever = HybridRetriever(None, _Embedder(), rrf_k=60, keyword_weight=weight)  # type: ignore[arg-type]
        return retriever._fuse(([1, 2], 1.0), ([2, 3], weight))

    equal = fuse(1.0)
    assert equal[2] > equal[1] > equal[3]  # in both rankings beats rank 1 in one

    vector_only = fuse(0.0)
    assert vector_only[1] > vector_only[2] > vector_only[3]  # vector order wins
    assert 3 in vector_only  # keyword-only hits are kept, ranked last (tie-breaker)
