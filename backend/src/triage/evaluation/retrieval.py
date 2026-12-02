"""Retrieval evaluation: does the knowledge-base search surface the right policy?

Relevance ground truth: a document is relevant to a ticket when the document declares the
ticket's intent in its front matter (``intents: ...``). Metrics are computed at the
document level (several chunks of the same document count once), which is what the
agent needs: the right policy page in its context.

- hit@k: share of tickets with at least one relevant document in the top k.
- MRR@k: mean of 1 / rank of the first relevant document (0 if none in the top k).
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from triage.data.tickets import TicketRecord
from triage.domain.taxonomy import Intent, Language
from triage.rag.documents import KbDocument
from triage.rag.embeddings import Embedder
from triage.rag.retrieval import Retriever, SearchMode

CUTOFFS = (1, 3, 5)
MRR_CUTOFF = 10


@dataclass(frozen=True, slots=True)
class ModeResult:
    mode: SearchMode
    n: int
    hits: dict[int, float]  # cutoff -> hit rate
    mrr: float


@dataclass(frozen=True, slots=True)
class Miss:
    ticket_id: str
    intent: Intent
    body: str
    expected: list[str]
    got: list[str]


@dataclass(frozen=True, slots=True)
class RetrievalReport:
    embedder: str
    results: list[ModeResult]
    hybrid_misses: list[Miss]
    per_intent_hybrid_hit3: dict[Intent, float]


def relevance_from_kb(documents: Sequence[KbDocument]) -> dict[Intent, set[str]]:
    relevant: dict[Intent, set[str]] = defaultdict(set)
    for doc in documents:
        for intent in doc.intents:
            relevant[intent].add(doc.doc_id)
    return dict(relevant)


def unique_docs(doc_ids: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(doc_ids))


def first_relevant_rank(ranked_docs: Sequence[str], relevant: set[str]) -> int | None:
    for rank, doc_id in enumerate(ranked_docs, start=1):
        if doc_id in relevant:
            return rank
    return None


async def evaluate_retrieval(
    retriever: Retriever,
    embedder: Embedder,
    tickets: Sequence[TicketRecord],
    relevant: Mapping[Intent, set[str]],
    *,
    modes: Sequence[SearchMode] = tuple(SearchMode),
) -> RetrievalReport:
    # One batched embedding call for all queries, reused by every mode.
    vectors = await embedder.embed_queries([t.body for t in tickets])

    results: list[ModeResult] = []
    misses: list[Miss] = []
    per_intent: dict[Intent, list[bool]] = defaultdict(list)
    for mode in modes:
        ranks: list[int | None] = []
        for ticket, vector in zip(tickets, vectors, strict=True):
            chunks = await retriever.search(
                ticket.body,
                language=Language(ticket.language),
                top_k=MRR_CUTOFF * 3,  # chunks; deduplicated to documents below
                mode=mode,
                query_vector=vector,
            )
            docs = unique_docs([c.doc_id for c in chunks])[:MRR_CUTOFF]
            expected = relevant.get(ticket.labels.intent, set())
            rank = first_relevant_rank(docs, expected)
            ranks.append(rank)
            if mode is SearchMode.HYBRID:
                per_intent[ticket.labels.intent].append(rank is not None and rank <= 3)
                if rank is None or rank > 3:
                    misses.append(
                        Miss(
                            ticket.ticket_id,
                            ticket.labels.intent,
                            ticket.body,
                            sorted(expected),
                            docs[:3],
                        )
                    )
        n = len(ranks)
        results.append(
            ModeResult(
                mode=mode,
                n=n,
                hits={k: sum(1 for r in ranks if r is not None and r <= k) / n for k in CUTOFFS},
                mrr=sum(1 / r for r in ranks if r is not None) / n,
            )
        )
    return RetrievalReport(
        embedder=embedder.model_id,
        results=results,
        hybrid_misses=misses,
        per_intent_hybrid_hit3={i: sum(v) / len(v) for i, v in sorted(per_intent.items())},
    )


def render_markdown(report: RetrievalReport, *, dataset: str, max_misses: int = 15) -> str:
    lines = [
        "# Retrieval evaluation",
        "",
        f"- Generated: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"- Dataset: {dataset}",
        f"- Embedder: `{report.embedder}`",
        "- Relevance: a document is relevant when it declares the ticket's intent.",
        "- Metrics are document-level (chunks of the same document count once).",
        "",
        "| Mode | Tickets | Hit@1 | Hit@3 | Hit@5 | MRR@10 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in report.results:
        hits = " | ".join(f"{r.hits[k]:.1%}" for k in CUTOFFS)
        lines.append(f"| {r.mode.value} | {r.n} | {hits} | {r.mrr:.3f} |")

    weakest = sorted(report.per_intent_hybrid_hit3.items(), key=lambda kv: kv[1])[:8]
    lines += ["", "## Weakest intents (hybrid, Hit@3)", "", "| Intent | Hit@3 |", "|---|---:|"]
    lines += [f"| {intent.value} | {score:.0%} |" for intent, score in weakest]

    lines += [
        "",
        f"## Sample misses (hybrid, no relevant document in the top 3: "
        f"{len(report.hybrid_misses)} in total)",
        "",
    ]
    for miss in report.hybrid_misses[:max_misses]:
        lines.append(
            f'- `{miss.ticket_id}` **{miss.intent.value}**: "{miss.body}" — expected '
            f"{', '.join(miss.expected)}; got {', '.join(miss.got) or 'nothing'}"
        )
    return "\n".join(lines) + "\n"
