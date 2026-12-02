"""Incremental knowledge-base indexing.

A document is (re-)embedded only when its content, the embedding model or the chunker
changed. Documents removed from disk are removed from the index. Embedding calls happen
*before* the write transaction, so no database transaction is held open during network I/O.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.db.models import KbChunkRow, KbDocumentRow
from triage.domain.taxonomy import Language
from triage.logging import get_logger
from triage.rag.chunking import CHUNKER_VERSION, Chunk, chunk_document
from triage.rag.documents import KbDocument
from triage.rag.embeddings import Embedder

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class IngestReport:
    added: int
    updated: int
    unchanged: int
    deleted: int
    chunks_embedded: int


def index_version(embedder: Embedder) -> str:
    return f"{embedder.model_id}|chunker-{CHUNKER_VERSION}"


async def ingest_knowledge_base(
    session_factory: async_sessionmaker[AsyncSession],
    documents: Sequence[KbDocument],
    embedder: Embedder,
) -> IngestReport:
    version = index_version(embedder)

    async with session_factory() as session:
        rows = (await session.scalars(select(KbDocumentRow))).all()
        existing = {(r.doc_id, r.language): (r.content_hash, r.index_version) for r in rows}

    stale = [
        d for d in documents if existing.get((d.doc_id, d.language)) != (d.content_hash, version)
    ]
    chunked: list[tuple[KbDocument, list[Chunk]]] = [(d, chunk_document(d)) for d in stale]
    texts = [c.embedding_text() for _, chunks in chunked for c in chunks]
    vectors: Iterator[list[float]] = iter(await embedder.embed_documents(texts) if texts else [])

    wanted = {(d.doc_id, d.language) for d in documents}
    added = updated = deleted = 0
    async with session_factory.begin() as session:
        current = {
            (r.doc_id, r.language): r for r in (await session.scalars(select(KbDocumentRow))).all()
        }
        for key, row in current.items():
            if key not in wanted:
                await session.delete(row)
                deleted += 1
        for doc, chunks in chunked:
            old = current.get((doc.doc_id, doc.language))
            if old is not None:
                await session.delete(old)
                await session.flush()  # free the (doc_id, language) unique key
                updated += 1
            else:
                added += 1
            session.add(_document_row(doc, chunks, vectors, version))

    report = IngestReport(
        added=added,
        updated=updated,
        unchanged=len(documents) - len(stale),
        deleted=deleted,
        chunks_embedded=len(texts),
    )
    logger.info("knowledge_base_indexed", index_version=version, **_as_dict(report))
    return report


def _document_row(
    doc: KbDocument, chunks: Sequence[Chunk], vectors: Iterator[list[float]], version: str
) -> KbDocumentRow:
    return KbDocumentRow(
        doc_id=doc.doc_id,
        language=Language(doc.language),
        title=doc.title,
        intents=[i.value for i in doc.intents],
        content_hash=doc.content_hash,
        index_version=version,
        chunks=[
            KbChunkRow(
                chunk_index=chunk.index,
                language=doc.language,
                heading=chunk.heading,
                content=chunk.content,
                embedding=next(vectors),
            )
            for chunk in chunks
        ],
    )


def _as_dict(report: IngestReport) -> dict[str, int]:
    return {
        "added": report.added,
        "updated": report.updated,
        "unchanged": report.unchanged,
        "deleted": report.deleted,
        "chunks_embedded": report.chunks_embedded,
    }
