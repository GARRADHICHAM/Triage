"""JSON Lines persistence for Pydantic records (atomic writes)."""

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path

from pydantic import BaseModel

from triage.errors import DatasetError


def write_jsonl(path: Path, records: Iterable[BaseModel]) -> int:
    """Write one JSON object per line; the target is replaced atomically. Returns the count."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    tmp = Path(tmp_name)
    count = 0
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for record in records:
                fh.write(record.model_dump_json() + "\n")
                count += 1
        tmp.chmod(0o644)  # mkstemp creates 0600 files
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return count


def read_jsonl[M: BaseModel](path: Path, model: type[M]) -> list[M]:
    if not path.exists():
        msg = f"File not found: {path}"
        raise DatasetError(msg)
    with path.open(encoding="utf-8") as fh:
        return [model.model_validate_json(line) for line in fh if line.strip()]
