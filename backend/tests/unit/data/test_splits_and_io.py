from collections import Counter
from pathlib import Path

import pytest
from pydantic import BaseModel

from triage.data.io import read_jsonl, write_jsonl
from triage.data.splits import stratified_split
from triage.errors import DatasetError

ITEMS = [(cls, i) for cls in "abc" for i in range(50)]


def _split(seed: int = 1) -> tuple[list[tuple[str, int]], ...]:
    s = stratified_split(
        ITEMS, key=lambda x: x[0], golden_per_class=5, test_fraction=0.2, seed=seed
    )
    return s.train, s.test, s.golden


def test_splits_are_disjoint_and_complete() -> None:
    train, test, golden = _split()

    assert len(train) + len(test) + len(golden) == len(ITEMS)
    assert set(train) | set(test) | set(golden) == set(ITEMS)
    assert not (set(train) & set(test))
    assert not (set(train) & set(golden))
    assert not (set(test) & set(golden))


def test_every_class_is_represented_proportionally() -> None:
    _train, test, golden = _split()

    assert Counter(c for c, _ in golden) == {"a": 5, "b": 5, "c": 5}
    assert Counter(c for c, _ in test) == {"a": 9, "b": 9, "c": 9}  # 20% of the remaining 45


def test_split_is_deterministic_per_seed() -> None:
    assert _split(seed=1) == _split(seed=1)
    assert _split(seed=1) != _split(seed=2)


def test_rejects_invalid_test_fraction() -> None:
    with pytest.raises(ValueError, match="test_fraction"):
        stratified_split(ITEMS, key=lambda x: x[0], golden_per_class=1, test_fraction=1.0, seed=0)


class _Rec(BaseModel):
    name: str
    score: float


def test_jsonl_round_trip(tmp_path: Path) -> None:
    records = [_Rec(name="é", score=1.5), _Rec(name="b", score=2)]
    path = tmp_path / "nested" / "out.jsonl"

    assert write_jsonl(path, records) == 2
    assert read_jsonl(path, _Rec) == records
    assert [p.name for p in path.parent.iterdir()] == ["out.jsonl"]  # no temp file left


def test_read_missing_jsonl(tmp_path: Path) -> None:
    with pytest.raises(DatasetError):
        read_jsonl(tmp_path / "missing.jsonl", _Rec)
