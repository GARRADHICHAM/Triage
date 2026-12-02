"""Knowledge-base documents: Markdown files with a small front-matter header.

Layout: ``data/kb/<language>/<id>.md``. Each document declares the intents it answers;
that mapping is the relevance ground truth for the retrieval evaluation.

    ---
    id: refunds
    title: Refunds
    intents: get_refund, track_refund
    ---
    # Refunds
    ...
"""

import hashlib
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from triage.domain.taxonomy import Intent, Language
from triage.errors import DatasetError

_FRONT_MATTER_DELIMITER = "---"


class KbDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str = Field(pattern=r"^[a-z0-9-]+$")
    language: Language
    title: str = Field(min_length=1)
    intents: tuple[Intent, ...] = Field(min_length=1)
    body: str = Field(min_length=1)
    source_path: str

    @field_validator("intents", mode="before")
    @classmethod
    def _split_intents(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(part.strip() for part in value.split(",") if part.strip())
        return value

    @property
    def content_hash(self) -> str:
        """Changes whenever anything that ends up in the index changes."""
        payload = "\n".join([self.title, ",".join(self.intents), self.body])
        return hashlib.sha256(payload.encode()).hexdigest()


def parse_document(path: Path, language: Language) -> KbDocument:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0].strip() != _FRONT_MATTER_DELIMITER:
        msg = f"{path}: missing front matter"
        raise DatasetError(msg)
    try:
        end = lines.index(_FRONT_MATTER_DELIMITER, 1)
    except ValueError:
        msg = f"{path}: unterminated front matter"
        raise DatasetError(msg) from None

    meta: dict[str, str] = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep:
            msg = f"{path}: invalid front-matter line {line!r}"
            raise DatasetError(msg)
        meta[key.strip()] = value.strip()

    try:
        return KbDocument.model_validate(
            {
                "doc_id": meta.get("id"),
                "language": language,
                "title": meta.get("title"),
                "intents": meta.get("intents", ""),
                "body": "\n".join(lines[end + 1 :]).strip(),
                "source_path": str(path),
            }
        )
    except ValidationError as exc:
        msg = f"{path}: {exc.errors()[0]['loc']}: {exc.errors()[0]['msg']}"
        raise DatasetError(msg) from exc


def load_knowledge_base(kb_dir: Path) -> list[KbDocument]:
    """Load every language folder and check the knowledge base is complete and consistent.

    Every document must exist in every language with the same intents, so a French
    ticket can always be answered from French sources.
    """
    documents: list[KbDocument] = []
    for language in Language:
        folder = kb_dir / language.value
        if not folder.is_dir():
            msg = f"Knowledge base folder missing: {folder}"
            raise DatasetError(msg)
        for path in sorted(folder.glob("*.md")):
            doc = parse_document(path, language)
            if doc.doc_id != path.stem:
                msg = f"{path}: id {doc.doc_id!r} does not match the file name"
                raise DatasetError(msg)
            documents.append(doc)

    by_id: dict[str, dict[Language, KbDocument]] = defaultdict(dict)
    for doc in documents:
        by_id[doc.doc_id][doc.language] = doc
    for doc_id, versions in sorted(by_id.items()):
        missing = set(Language) - set(versions)
        if missing:
            msg = f"Document {doc_id!r} is missing in: {', '.join(sorted(missing))}"
            raise DatasetError(msg)
        if len({frozenset(v.intents) for v in versions.values()}) > 1:
            msg = f"Document {doc_id!r} declares different intents across languages"
            raise DatasetError(msg)

    uncovered = set(Intent) - {i for doc in documents for i in doc.intents}
    if uncovered:
        msg = f"No knowledge-base document covers: {', '.join(sorted(uncovered))}"
        raise DatasetError(msg)
    return documents
