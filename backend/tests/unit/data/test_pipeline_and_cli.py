import csv
import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from triage.cli import app
from triage.config import get_settings
from triage.data.bitext import LOCAL_FILENAME
from triage.data.commerce import CommerceConfig
from triage.data.io import read_jsonl
from triage.data.pipeline import (
    GOLDEN_FILENAME,
    MANIFEST_FILENAME,
    BuildOptions,
    build_splits,
    write_splits,
)
from triage.data.tickets import TicketRecord
from triage.domain.taxonomy import INTENT_CATEGORY, Intent

INTENTS = [Intent.TRACK_ORDER, Intent.GET_INVOICE, Intent.NEWSLETTER_SUBSCRIPTION]
TEXT = {
    Intent.TRACK_ORDER: "where is order {{Order Number}} ({})",
    Intent.GET_INVOICE: "send invoice{{Invoice Number}} ({})",
    Intent.NEWSLETTER_SUBSCRIPTION: "subscribe me to the newsletter ({})",
}


@pytest.fixture
def raw_csv(tmp_path: Path) -> Path:
    path = tmp_path / "raw" / LOCAL_FILENAME
    path.parent.mkdir()
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["flags", "instruction", "category", "intent", "response"]
        )
        writer.writeheader()
        for intent in INTENTS:
            for i in range(20):
                writer.writerow(
                    {
                        "flags": "B",
                        "instruction": TEXT[intent].format(i),
                        "category": INTENT_CATEGORY[intent].value.upper(),
                        "intent": intent.value,
                        "response": "Sure, see {{Website URL}}.",
                    }
                )
        # exact duplicate (different case) must be dropped
        writer.writerow(
            {
                "flags": "B",
                "instruction": "SUBSCRIBE me to the newsletter (0)",
                "category": "SUBSCRIPTION",
                "intent": "newsletter_subscription",
                "response": "ok",
            }
        )
    return path


@pytest.fixture
def small_config(commerce_config: CommerceConfig) -> CommerceConfig:
    return replace(commerce_config, n_customers=80, n_orders=600)


def test_build_and_write_splits(
    raw_csv: Path, small_config: CommerceConfig, tmp_path: Path
) -> None:
    splits, manifest = build_splits(
        raw_csv, small_config, BuildOptions(golden_per_intent=4, test_fraction=0.25)
    )
    write_splits(splits, manifest, generated_dir=tmp_path / "gen", eval_dir=tmp_path / "eval")

    assert manifest.source_rows == 61
    assert manifest.unique_rows == 60
    assert manifest.split_sizes == {"train": 36, "test": 12, "golden": 12}
    golden = read_jsonl(tmp_path / "eval" / GOLDEN_FILENAME, TicketRecord)
    assert golden == splits.golden
    written = json.loads((tmp_path / "eval" / MANIFEST_FILENAME).read_text())
    assert written["seed"] == small_config.seed
    assert (tmp_path / "gen" / "tickets_train.jsonl").exists()


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[CliRunner]:
    monkeypatch.setenv("TRIAGE_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield CliRunner()
    get_settings.cache_clear()


def test_cli_seed_refuses_deployed_database(
    cli_env: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TRIAGE_ENVIRONMENT", "production")
    monkeypatch.setenv("TRIAGE_DB_PASSWORD", "from-secret-manager")
    # A valid production config needs API keys; set them so the CLI guard is what's tested.
    monkeypatch.setenv(
        "TRIAGE_API_KEYS", '{"ci": "a-long-enough-dummy-key-for-tests"}'
    )  # gitleaks:allow
    get_settings.cache_clear()

    result = cli_env.invoke(app, ["db", "seed"])

    assert result.exit_code == 1
    assert "--allow-deployed" in result.output


def test_cli_build_without_download_explains_what_to_do(cli_env: CliRunner) -> None:
    result = cli_env.invoke(app, ["data", "build"])

    assert result.exit_code != 0
    assert "triage data download" in str(result.exception)
