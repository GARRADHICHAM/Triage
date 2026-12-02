from pathlib import Path

import pytest

from triage.config import Settings
from triage.domain.taxonomy import Intent, Language
from triage.errors import DatasetError
from triage.rag.chunking import chunk_document
from triage.rag.documents import KbDocument, load_knowledge_base, parse_document

DOC = """---
id: refunds
title: Refunds
intents: get_refund, track_refund
---

# Refunds

Intro paragraph.

## Tracking a refund

| Status | Meaning |
|---|---|
| Paid | sent |

## Timing

Within 5 business days.
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _doc(body: str = "Some text.", title: str = "Doc") -> KbDocument:
    return KbDocument(
        doc_id="doc",
        language=Language.EN,
        title=title,
        intents=(Intent.REVIEW,),
        body=body,
        source_path="doc.md",
    )


# ---------------------------------------------------------------- parsing


def test_parse_document(tmp_path: Path) -> None:
    doc = parse_document(_write(tmp_path / "refunds.md", DOC), Language.EN)

    assert doc.doc_id == "refunds"
    assert doc.title == "Refunds"
    assert doc.intents == (Intent.GET_REFUND, Intent.TRACK_REFUND)
    assert doc.body.startswith("# Refunds")


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("# no front matter", "missing front matter"),
        ("---\nid: x\n", "unterminated"),
        ("---\nid x\n---\nbody", "invalid front-matter line"),
        ("---\nid: x\ntitle: X\nintents: fly_to_moon\n---\nbody", "intents"),
        ("---\nid: Bad Id\ntitle: X\nintents: review\n---\nbody", "doc_id"),
    ],
)
def test_parse_rejects_malformed_documents(tmp_path: Path, content: str, error: str) -> None:
    with pytest.raises(DatasetError, match=error):
        parse_document(_write(tmp_path / "x.md", content), Language.EN)


def test_content_hash_changes_with_content() -> None:
    assert _doc("a").content_hash != _doc("b").content_hash
    assert _doc("a").content_hash == _doc("a").content_hash


def test_committed_knowledge_base_is_complete_and_consistent() -> None:
    """Guards the real data/kb: every doc in both languages, every intent covered."""
    documents = load_knowledge_base(Settings(_env_file=None).data_dir / "kb")

    ids = {(d.doc_id, d.language) for d in documents}
    assert len(ids) == len(documents)
    assert {d.language for d in documents} == set(Language)
    assert {i for d in documents for i in d.intents} == set(Intent)


def test_load_detects_missing_translation(tmp_path: Path) -> None:
    _write(tmp_path / "en" / "refunds.md", DOC)
    (tmp_path / "fr").mkdir()

    with pytest.raises(DatasetError, match="missing in: fr"):
        load_knowledge_base(tmp_path)


def test_load_detects_file_name_mismatch(tmp_path: Path) -> None:
    _write(tmp_path / "en" / "other-name.md", DOC)
    (tmp_path / "fr").mkdir()

    with pytest.raises(DatasetError, match="does not match the file name"):
        load_knowledge_base(tmp_path)


def test_load_detects_uncovered_intents(tmp_path: Path) -> None:
    for language in ("en", "fr"):
        _write(tmp_path / language / "refunds.md", DOC)

    with pytest.raises(DatasetError, match="No knowledge-base document covers"):
        load_knowledge_base(tmp_path)


# ---------------------------------------------------------------- chunking


def test_one_chunk_per_section_with_heading_path(tmp_path: Path) -> None:
    doc = parse_document(_write(tmp_path / "refunds.md", DOC), Language.EN)

    chunks = chunk_document(doc)

    assert [c.heading for c in chunks] == [
        "Refunds",
        "Refunds > Tracking a refund",
        "Refunds > Timing",
    ]
    assert chunks[0].content == "Intro paragraph."
    assert "| Paid | sent |" in chunks[1].content
    assert [c.index for c in chunks] == [0, 1, 2]
    assert chunks[2].embedding_text() == "Refunds > Timing\n\nWithin 5 business days."


def test_long_sections_split_on_paragraphs_without_cutting_tables() -> None:
    table = "| a | b |\n|---|---|\n| 1 | 2 |"
    body = "## Big\n\n" + "\n\n".join(["x" * 60, table, "y" * 60, "z" * 60])

    chunks = chunk_document(_doc(body), max_chars=100)

    assert len(chunks) > 1
    assert all(c.heading == "Doc > Big" for c in chunks)
    assert any(table in c.content for c in chunks)  # the table is never split
    assert "".join(c.content for c in chunks).count("|") == table.count("|")
