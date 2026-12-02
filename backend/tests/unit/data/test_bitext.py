import csv
import hashlib
import io
from pathlib import Path

import pytest

from triage.data.bitext import (
    LOCAL_FILENAME,
    BitextRow,
    deduplicate,
    download_bitext,
    load_bitext,
)
from triage.domain.taxonomy import Category, Intent
from triage.errors import DatasetError

FIELDS = ["flags", "instruction", "category", "intent", "response"]


def _write_csv(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def _row(**overrides: str) -> dict[str, str]:
    base = {
        "flags": "BL",
        "instruction": "where is order {{Order Number}}",
        "category": "ORDER",
        "intent": "track_order",
        "response": "Your order is on its way.",
    }
    return base | overrides


def test_load_validates_and_normalizes_rows(tmp_path: Path) -> None:
    path = _write_csv(
        tmp_path / "b.csv",
        [_row(), _row(instruction="  bill please ", category="INVOICE", intent="get_invoice")],
    )

    rows = load_bitext(path)

    assert [r.row_index for r in rows] == [0, 1]
    assert rows[0].category is Category.ORDER
    assert rows[1].intent is Intent.GET_INVOICE
    assert rows[1].instruction == "bill please"


def test_load_rejects_category_intent_mismatch_with_row_number(tmp_path: Path) -> None:
    path = _write_csv(tmp_path / "b.csv", [_row(), _row(category="REFUND")])

    with pytest.raises(DatasetError, match="row 1"):
        load_bitext(path)


def test_load_rejects_unknown_intent(tmp_path: Path) -> None:
    path = _write_csv(tmp_path / "b.csv", [_row(intent="teleport_order")])

    with pytest.raises(DatasetError, match="1 invalid rows"):
        load_bitext(path)


def test_load_missing_file_points_to_download_command(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="triage data download"):
        load_bitext(tmp_path / "nope.csv")


def test_offensive_flag() -> None:
    row = BitextRow.model_validate(_row(flags="BLW") | {"row_index": 0})

    assert row.is_offensive


def test_deduplicate_ignores_case_and_whitespace() -> None:
    rows = [
        BitextRow.model_validate(_row(instruction=text) | {"row_index": i})
        for i, text in enumerate(["Where is my order", "where  is my ORDER ", "cancel it"])
    ]

    unique = deduplicate(rows)

    assert [r.row_index for r in unique] == [0, 2]


class _FakeOpener:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.calls = 0

    def __call__(self, url: str) -> io.BytesIO:
        self.calls += 1
        return io.BytesIO(self.payload)


def test_download_verifies_checksum_and_writes_file(tmp_path: Path) -> None:
    payload = b"flags,instruction\n"
    opener = _FakeOpener(payload)

    path = download_bitext(
        tmp_path, expected_sha256=hashlib.sha256(payload).hexdigest(), opener=opener
    )

    assert path == tmp_path / LOCAL_FILENAME
    assert path.read_bytes() == payload


def test_download_rejects_tampered_file_and_leaves_nothing_behind(tmp_path: Path) -> None:
    opener = _FakeOpener(b"tampered")

    with pytest.raises(DatasetError, match="Checksum mismatch"):
        download_bitext(tmp_path, expected_sha256="0" * 64, opener=opener)

    assert list(tmp_path.iterdir()) == []


def test_download_skips_network_when_verified_copy_exists(tmp_path: Path) -> None:
    payload = b"already here"
    (tmp_path / LOCAL_FILENAME).write_bytes(payload)
    opener = _FakeOpener(b"should not be used")

    download_bitext(tmp_path, expected_sha256=hashlib.sha256(payload).hexdigest(), opener=opener)

    assert opener.calls == 0
