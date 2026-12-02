"""Bitext customer-support dataset: pinned download, schema validation, de-duplication.

Source: https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset
License: CDLA-Sharing-1.0 (derived data must keep the same license; see data/eval/README.md).

The download is pinned to a dataset commit *and* a SHA-256 checksum, so a silently
changed upstream file can never alter our splits or evaluation set.
"""

import csv
import hashlib
import os
import re
import tempfile
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import IO, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from triage.domain.taxonomy import INTENT_CATEGORY, Category, Intent
from triage.errors import DatasetError
from triage.logging import get_logger

BITEXT_REPO: Final = "bitext/Bitext-customer-support-llm-chatbot-training-dataset"
BITEXT_REVISION: Final = "430d1a89bd93bd1fa23c16f29dd53e73f0087443"
BITEXT_FILENAME: Final = "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv"
BITEXT_SHA256: Final = "6f81102b0100b97b8468eb04368033a23206bf1fde9d53500d5806ec1001a434"
BITEXT_URL: Final = (
    f"https://huggingface.co/datasets/{BITEXT_REPO}/resolve/{BITEXT_REVISION}/{BITEXT_FILENAME}"
)
LOCAL_FILENAME: Final = "bitext.csv"

_CHUNK = 1 << 16
_WHITESPACE = re.compile(r"\s+")

logger = get_logger(__name__)

Opener = Callable[[str], IO[bytes]]


def _default_opener(url: str) -> IO[bytes]:
    response: IO[bytes] = urllib.request.urlopen(url, timeout=60)  # noqa: S310 - fixed https URL
    return response


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def download_bitext(
    dest_dir: Path,
    *,
    url: str = BITEXT_URL,
    expected_sha256: str = BITEXT_SHA256,
    opener: Opener = _default_opener,
) -> Path:
    """Download the CSV into ``dest_dir`` unless a verified copy is already there."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / LOCAL_FILENAME
    if dest.exists() and sha256_of(dest) == expected_sha256:
        logger.info("bitext_already_present", path=str(dest))
        return dest

    digest = hashlib.sha256()
    fd, tmp_name = tempfile.mkstemp(dir=dest_dir, suffix=".part")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, opener(url) as response:
            while chunk := response.read(_CHUNK):
                digest.update(chunk)
                out.write(chunk)
        actual = digest.hexdigest()
        if actual != expected_sha256:
            msg = f"Checksum mismatch for {url}: expected {expected_sha256}, got {actual}"
            raise DatasetError(msg)
        tmp.chmod(0o644)  # mkstemp creates 0600 files
        tmp.replace(dest)  # atomic: never leaves a half-written dataset behind
    finally:
        tmp.unlink(missing_ok=True)
    logger.info("bitext_downloaded", path=str(dest), sha256=expected_sha256)
    return dest


class BitextRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    row_index: int = Field(ge=0)
    flags: str
    instruction: str = Field(min_length=1)
    category: Category
    intent: Intent
    response: str = Field(min_length=1)

    @field_validator("category", mode="before")
    @classmethod
    def _lowercase_category(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @field_validator("instruction", "response")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @model_validator(mode="after")
    def _category_matches_intent(self) -> "BitextRow":
        expected = INTENT_CATEGORY[self.intent]
        if self.category is not expected:
            msg = f"intent {self.intent} belongs to {expected}, got {self.category}"
            raise ValueError(msg)
        return self

    @property
    def is_offensive(self) -> bool:
        """Bitext flag ``W``: the customer uses offensive language."""
        return "W" in self.flags


def load_bitext(path: Path) -> list[BitextRow]:
    """Parse and validate every row. Fails loudly (with line numbers) on any bad row."""
    if not path.exists():
        msg = f"Dataset not found at {path}. Run `triage data download` first."
        raise DatasetError(msg)

    rows: list[BitextRow] = []
    errors: list[str] = []
    with path.open(encoding="utf-8", newline="") as fh:
        for index, raw in enumerate(csv.DictReader(fh)):
            try:
                rows.append(BitextRow.model_validate({**raw, "row_index": index}))
            except ValidationError as exc:
                errors.append(f"row {index}: {exc.errors()[0]['msg']}")
    if errors:
        preview = "; ".join(errors[:5])
        msg = f"{len(errors)} invalid rows in {path.name}: {preview}"
        raise DatasetError(msg)
    return rows


def normalize_text(text: str) -> str:
    return _WHITESPACE.sub(" ", text.strip().lower())


def deduplicate(rows: Iterable[BitextRow]) -> list[BitextRow]:
    """Drop rows whose instruction is identical (case/whitespace-insensitive) to an earlier one.

    Without this, the same ticket text could land in both train and test splits.
    """
    seen: set[str] = set()
    unique: list[BitextRow] = []
    for row in rows:
        key = normalize_text(row.instruction)
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique
