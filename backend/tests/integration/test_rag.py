"""Knowledge-base indexing and hybrid search against real Postgres + pgvector.

Uses the offline HashingEmbedder: these tests check storage, incremental indexing,
SQL search and fusion, not embedding quality (that is the retrieval evaluation's job).
"""

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from triage.config import Settings
from triage.db.models import KbChunkRow, KbDocumentRow
from triage.db.session import create_session_factory
from triage.domain.taxonomy import Language
from triage.rag.documents import KbDocument, load_knowledge_base
from triage.rag.embeddings import HashingEmbedder
from triage.rag.ingest import ingest_knowledge_base
from triage.rag.retrieval import HybridRetriever, SearchMode

pytestmark = pytest.mark.integration


class _OtherModelEmbedder(HashingEmbedder):
    @property
    def model_id(self) -> str:
        return "other-model@768"


@pytest.fixture(scope="module")
def documents() -> list[KbDocument]:
    return load_knowledge_base(Settings(_env_file=None).data_dir / "kb")


@pytest.fixture
async def sessions(migrated_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    factory = create_session_factory(migrated_engine)
    async with factory.begin() as session:  # start each test from an empty index
        await session.execute(delete(KbDocumentRow))
    return factory


async def _count(factory: async_sessionmaker[AsyncSession], model: type[object]) -> int:
    async with factory() as session:
        return int(await session.scalar(select(func.count()).select_from(model)) or 0)


async def test_ingest_indexes_every_document_and_chunk(
    sessions: async_sessionmaker[AsyncSession], documents: list[KbDocument]
) -> None:
    report = await ingest_knowledge_base(sessions, documents, HashingEmbedder())

    assert report.added == len(documents)
    assert await _count(sessions, KbDocumentRow) == len(documents)
    assert await _count(sessions, KbChunkRow) == report.chunks_embedded > len(documents)


async def test_ingest_is_incremental(
    sessions: async_sessionmaker[AsyncSession], documents: list[KbDocument]
) -> None:
    await ingest_knowledge_base(sessions, documents, HashingEmbedder())

    unchanged = await ingest_knowledge_base(sessions, documents, HashingEmbedder())
    edited = [
        documents[0].model_copy(update={"body": documents[0].body + "\n\nNew paragraph."}),
        *documents[2:],
    ]
    changed = await ingest_knowledge_base(sessions, edited, HashingEmbedder())
    new_model = await ingest_knowledge_base(sessions, edited, _OtherModelEmbedder())

    assert (unchanged.unchanged, unchanged.chunks_embedded) == (len(documents), 0)
    assert (changed.updated, changed.deleted, changed.unchanged) == (1, 1, len(documents) - 2)
    assert new_model.updated == len(edited)  # another vector space: everything re-embedded
    assert await _count(sessions, KbDocumentRow) == len(edited)


async def test_search_modes_find_relevant_policies(
    sessions: async_sessionmaker[AsyncSession], documents: list[KbDocument]
) -> None:
    embedder = HashingEmbedder()
    await ingest_knowledge_base(sessions, documents, embedder)
    retriever = HybridRetriever(sessions, embedder)

    # Exact rare term: full-text search's strength. (Postgres ts_rank has no IDF, so in a
    # longer query a frequent word like "carrier" can outrank it: one reason for hybrid.)
    keyword = await retriever.search("Chronopost", language=Language.EN, mode=SearchMode.KEYWORD)
    hybrid = await retriever.search(
        "I forgot my password and the reset link expired", language=Language.EN
    )

    assert keyword[0].doc_id == "shipping-delivery"
    assert keyword[0].keyword_rank == 1
    assert keyword[0].vector_rank is None
    assert hybrid[0].doc_id == "login-and-password"
    assert hybrid[0].vector_rank is not None
    assert hybrid[0].keyword_rank is not None
    assert hybrid == sorted(hybrid, key=lambda c: -c.score)


async def test_search_is_restricted_to_the_language_and_stems_french(
    sessions: async_sessionmaker[AsyncSession], documents: list[KbDocument]
) -> None:
    embedder = HashingEmbedder()
    await ingest_knowledge_base(sessions, documents, embedder)
    retriever = HybridRetriever(sessions, embedder)

    # "remboursé" is only stemmed to the documents' "remboursement" by the French config
    results = await retriever.search(
        "quand serai-je remboursé ?", language=Language.FR, mode=SearchMode.KEYWORD, top_k=10
    )

    assert results
    assert all(
        r.title in {d.title for d in documents if d.language is Language.FR} for r in results
    )
    assert {"refunds", "order-cancellation"} & {r.doc_id for r in results}


async def test_search_with_no_keyword_match_returns_vector_results_only(
    sessions: async_sessionmaker[AsyncSession], documents: list[KbDocument]
) -> None:
    embedder = HashingEmbedder()
    await ingest_knowledge_base(sessions, documents, embedder)
    retriever = HybridRetriever(sessions, embedder)

    results = await retriever.search("zzzz qqqq", language=Language.EN, top_k=3)

    assert len(results) == 3
    assert all(r.keyword_rank is None for r in results)
