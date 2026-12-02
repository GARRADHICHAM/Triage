"""End-to-end dataset build: Bitext CSV -> labelled tickets -> train/test/golden files."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from triage import __version__
from triage.data.bitext import BITEXT_REVISION, BITEXT_SHA256, deduplicate, load_bitext
from triage.data.commerce import CommerceConfig, generate_commerce
from triage.data.io import write_jsonl
from triage.data.splits import Splits, stratified_split
from triage.data.tickets import TicketBuildConfig, TicketBuilder, TicketRecord

GOLDEN_FILENAME = "golden_en.jsonl"
MANIFEST_FILENAME = "dataset_manifest.json"


@dataclass(frozen=True, slots=True)
class BuildOptions:
    golden_per_intent: int = 6
    test_fraction: float = 0.1


class DatasetManifest(BaseModel):
    """Committed next to the golden set: proves which inputs produced it."""

    generator_version: str
    source_revision: str
    source_sha256: str
    seed: int
    reference_time: datetime
    source_rows: int
    unique_rows: int
    split_sizes: dict[str, int]
    urgency_distribution: dict[str, int]
    tickets_with_pii: int
    tickets_with_order: int


def build_splits(
    csv_path: Path, commerce_config: CommerceConfig, options: BuildOptions
) -> tuple[Splits[TicketRecord], DatasetManifest]:
    rows = load_bitext(csv_path)
    unique = deduplicate(rows)
    commerce = generate_commerce(commerce_config)
    tickets = TicketBuilder(commerce, TicketBuildConfig(seed=commerce_config.seed)).build(unique)
    splits = stratified_split(
        tickets,
        key=lambda t: t.labels.intent,
        golden_per_class=options.golden_per_intent,
        test_fraction=options.test_fraction,
        seed=commerce_config.seed,
    )
    manifest = DatasetManifest(
        generator_version=__version__,
        source_revision=BITEXT_REVISION,
        source_sha256=BITEXT_SHA256,
        seed=commerce_config.seed,
        reference_time=commerce_config.reference_time,
        source_rows=len(rows),
        unique_rows=len(unique),
        split_sizes={
            "train": len(splits.train),
            "test": len(splits.test),
            "golden": len(splits.golden),
        },
        urgency_distribution=dict(sorted(Counter(t.labels.urgency.value for t in tickets).items())),
        tickets_with_pii=sum(1 for t in tickets if t.labels.pii),
        tickets_with_order=sum(1 for t in tickets if t.order_number),
    )
    return splits, manifest


def write_splits(
    splits: Splits[TicketRecord], manifest: DatasetManifest, *, generated_dir: Path, eval_dir: Path
) -> None:
    write_jsonl(generated_dir / "tickets_train.jsonl", splits.train)
    write_jsonl(generated_dir / "tickets_test.jsonl", splits.test)
    write_jsonl(eval_dir / GOLDEN_FILENAME, splits.golden)
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / MANIFEST_FILENAME).write_text(
        manifest.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
