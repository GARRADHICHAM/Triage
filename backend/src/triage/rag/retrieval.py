"""Hybrid retrieval over the knowledge base: dense vectors + full-text, fused with RRF.

Why hybrid: embeddings capture paraphrases ("my parcel never came" ~ "lost orders"),
while full-text search nails exact terms that embeddings blur (an order or invoice
number, "3-D Secure", "Chronopost"). Reciprocal Rank Fusion combines the two rankings
without having to calibrate their incompatible scores:

    score(chunk) = sum over rankings of weight / (rrf_k + rank)

The keyword weight is tuned on a dev sample (never on the golden set), see ADR 0003.

Results are always restricted to the ticket's language.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.db.models import KbChunkRow, KbDocumentRow
from triage.domain.taxonomy import Language
from triage.rag.embeddings import Embedder

_TS_CONFIG: Final = {Language.EN: "english", Language.FR: "french"}

# plainto_tsquery() ANDs every word; support tickets are noisy, so OR them and let
# ts_rank_cd reward chunks that match more (and denser) terms.
_KEYWORD_SQL: Final = text(
    """
    SELECT c.id, ts_rank_cd(c.search_vector, q.query) AS rank
    FROM kb_chunks AS c,
         (SELECT replace(plainto_tsquery(CAST(:config AS regconfig), :query)::text, '&', '|')
                 ::tsquery AS query) AS q
    WHERE c.language = :language AND c.search_vector @@ q.query
    ORDER BY rank DESC, c.id
    LIMIT :limit
    """
)


class SearchMode(StrEnum):
    HYBRID = "hybrid"
    VECTOR = "vector"
    KEYWORD = "keyword"


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: int
    doc_id: str
    title: str
    heading: str
    content: str
    score: float
    vector_rank: int | None
    keyword_rank: int | None


class Retriever(Protocol):
    async def search(
        self,
        query: str,
        *,
        language: Language,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        query_vector: Sequence[float] | None = None,
    ) -> list[RetrievedChunk]: ...


class HybridRetriever:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        *,
        candidates: int = 20,
        rrf_k: int = 60,
        keyword_weight: float = 1.0,
    ) -> None:
        self._session_factory = session_factory
        self._embedder = embedder
        self._candidates = candidates
        self._rrf_k = rrf_k
        self._keyword_weight = keyword_weight

    async def search(
        self,
        query: str,
        *,
        language: Language,
        top_k: int = 5,
        mode: SearchMode = SearchMode.HYBRID,
        query_vector: Sequence[float] | None = None,
    ) -> list[RetrievedChunk]:
        vector_ids: list[int] = []
        keyword_ids: list[int] = []
        async with self._session_factory() as session:
            if mode in (SearchMode.HYBRID, SearchMode.VECTOR):
                vector = query_vector or await self._embedder.embed_query(query)
                vector_ids = await self._vector_candidates(session, vector, language)
            if mode in (SearchMode.HYBRID, SearchMode.KEYWORD):
                keyword_ids = await self._keyword_candidates(session, query, language)

            scores = self._fuse((vector_ids, 1.0), (keyword_ids, self._keyword_weight))
            ranked = sorted(scores, key=lambda cid: (-scores[cid], cid))[:top_k]
            details = await self._load(session, ranked)

        vector_rank = {cid: i for i, cid in enumerate(vector_ids, start=1)}
        keyword_rank = {cid: i for i, cid in enumerate(keyword_ids, start=1)}
        return [
            RetrievedChunk(
                chunk_id=cid,
                doc_id=details[cid][0],
                title=details[cid][1],
                heading=details[cid][2],
                content=details[cid][3],
                score=scores[cid],
                vector_rank=vector_rank.get(cid),
                keyword_rank=keyword_rank.get(cid),
            )
            for cid in ranked
        ]

    def _fuse(self, *rankings: tuple[list[int], float]) -> dict[int, float]:
        """Weighted RRF. A zero-weight ranking still breaks ties (tiny epsilon weight)."""
        scores: dict[int, float] = {}
        for ranking, weight in rankings:
            effective = weight if weight > 0 else 1e-6
            for rank, chunk_id in enumerate(ranking, start=1):
                scores[chunk_id] = scores.get(chunk_id, 0.0) + effective / (self._rrf_k + rank)
        return scores

    async def _vector_candidates(
        self, session: AsyncSession, vector: Sequence[float], language: Language
    ) -> list[int]:
        stmt = (
            select(KbChunkRow.id)
            .where(KbChunkRow.language == language)
            .order_by(KbChunkRow.embedding.cosine_distance(list(vector)), KbChunkRow.id)
            .limit(self._candidates)
        )
        return list((await session.scalars(stmt)).all())

    async def _keyword_candidates(
        self, session: AsyncSession, query: str, language: Language
    ) -> list[int]:
        result = await session.execute(
            _KEYWORD_SQL,
            {
                "config": _TS_CONFIG[language],
                "query": query,
                "language": language.value,
                "limit": self._candidates,
            },
        )
        return [row.id for row in result]

    async def _load(
        self, session: AsyncSession, chunk_ids: Sequence[int]
    ) -> dict[int, tuple[str, str, str, str]]:
        if not chunk_ids:
            return {}
        stmt = (
            select(
                KbChunkRow.id,
                KbDocumentRow.doc_id,
                KbDocumentRow.title,
                KbChunkRow.heading,
                KbChunkRow.content,
            )
            .join(KbDocumentRow, KbDocumentRow.id == KbChunkRow.document_id)
            .where(KbChunkRow.id.in_(chunk_ids))
        )
        return {
            row.id: (row.doc_id, row.title, row.heading, row.content)
            for row in await session.execute(stmt)
        }
