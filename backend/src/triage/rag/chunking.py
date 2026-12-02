"""Structure-aware chunking for Markdown policy documents.

Policy pages are short and organised by ``##`` sections, and a section is the natural
unit an answer cites ("Refunds > Tracking a refund"). So:

- one chunk per section, prefixed with its heading path for context;
- sections longer than ``max_chars`` are split on paragraph boundaries (tables and lists
  are never cut in the middle), with the heading repeated in each part.
"""

from dataclasses import dataclass

from triage.rag.documents import KbDocument

CHUNKER_VERSION = "1"  # bump when chunking changes, to force re-indexing
DEFAULT_MAX_CHARS = 1500


@dataclass(frozen=True, slots=True)
class Chunk:
    index: int
    heading: str  # "Refunds > Tracking a refund"
    content: str  # the section text, as shown to the LLM and cited

    def embedding_text(self) -> str:
        """Text sent to the embedding model: heading context + content."""
        return f"{self.heading}\n\n{self.content}"


def _sections(body: str) -> list[tuple[str | None, str]]:
    sections: list[tuple[str | None, str]] = []
    heading: str | None = None
    lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((heading, "\n".join(lines).strip()))
            heading, lines = line[3:].strip(), []
        elif line.startswith("# "):
            continue  # document title: already carried by the heading path
        else:
            lines.append(line)
    sections.append((heading, "\n".join(lines).strip()))
    return [(h, text) for h, text in sections if text]


def _split_paragraphs(text: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if current and len(candidate) > max_chars:
            parts.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def chunk_document(doc: KbDocument, *, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section, text in _sections(doc.body):
        heading = f"{doc.title} > {section}" if section else doc.title
        for part in _split_paragraphs(text, max_chars):
            chunks.append(Chunk(index=len(chunks), heading=heading, content=part))
    return chunks
