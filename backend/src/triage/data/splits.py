"""Deterministic stratified splits: golden (evaluation), test, train."""

import random
from collections import defaultdict
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Splits[T]:
    train: list[T]
    test: list[T]
    golden: list[T]


def stratified_split[T](
    items: Sequence[T],
    key: Callable[[T], Hashable],
    *,
    golden_per_class: int,
    test_fraction: float,
    seed: int,
) -> Splits[T]:
    """Per class: ``golden_per_class`` items to golden, ``test_fraction`` of the rest to test.

    Every class is represented in every split (when it has enough items), and the result
    depends only on ``seed`` and the input order — never on hash randomization.
    """
    if not 0 <= test_fraction < 1:
        msg = f"test_fraction must be in [0, 1), got {test_fraction}"
        raise ValueError(msg)

    by_class: dict[Hashable, list[int]] = defaultdict(list)
    for index, item in enumerate(items):
        by_class[key(item)].append(index)

    rng = random.Random(seed)
    golden_idx: list[int] = []
    test_idx: list[int] = []
    train_idx: list[int] = []
    for cls in sorted(by_class, key=str):
        indices = by_class[cls][:]
        rng.shuffle(indices)
        golden, rest = indices[:golden_per_class], indices[golden_per_class:]
        n_test = round(len(rest) * test_fraction)
        golden_idx += golden
        test_idx += rest[:n_test]
        train_idx += rest[n_test:]

    def pick(indices: list[int]) -> list[T]:
        return [items[i] for i in sorted(indices)]  # keep source order

    return Splits(train=pick(train_idx), test=pick(test_idx), golden=pick(golden_idx))
