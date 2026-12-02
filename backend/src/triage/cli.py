"""Command-line entry point: ``uv run triage --help``."""

import asyncio
from typing import Annotated

import typer

from triage.config import get_settings
from triage.data.bitext import LOCAL_FILENAME, download_bitext
from triage.data.commerce import CommerceConfig, generate_commerce
from triage.data.pipeline import BuildOptions, build_splits, write_splits
from triage.data.seed import seed_commerce
from triage.db.engine import create_db_engine
from triage.logging import configure_logging

app = typer.Typer(no_args_is_help=True, help="Triage operational commands.")
data_app = typer.Typer(no_args_is_help=True, help="Dataset preparation.")
db_app = typer.Typer(no_args_is_help=True, help="Database utilities.")
app.add_typer(data_app, name="data")
app.add_typer(db_app, name="db")


@app.callback()
def _setup() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)


@data_app.command("download")
def download() -> None:
    """Download the pinned Bitext CSV into data/raw (verified by SHA-256)."""
    path = download_bitext(get_settings().data_dir / "raw")
    typer.echo(f"Dataset ready: {path}")


@data_app.command("build")
def build(
    golden_per_intent: Annotated[int, typer.Option(min=1)] = 6,
    test_fraction: Annotated[float, typer.Option(min=0.0, max=0.5)] = 0.1,
) -> None:
    """Build labelled tickets and write train/test (data/generated) and golden (data/eval)."""
    data_dir = get_settings().data_dir
    splits, manifest = build_splits(
        data_dir / "raw" / LOCAL_FILENAME,
        CommerceConfig(),
        BuildOptions(golden_per_intent=golden_per_intent, test_fraction=test_fraction),
    )
    write_splits(splits, manifest, generated_dir=data_dir / "generated", eval_dir=data_dir / "eval")
    typer.echo(manifest.model_dump_json(indent=2))


@db_app.command("seed")
def seed(
    allow_deployed: Annotated[
        bool, typer.Option(help="Required to seed a staging/production database.")
    ] = False,
) -> None:
    """Replace customers, products, orders and refunds with the synthetic back office."""
    settings = get_settings()
    if settings.is_deployed and not allow_deployed:
        typer.echo(f"Refusing to seed a {settings.environment} database without --allow-deployed.")
        raise typer.Exit(code=1)

    async def _run() -> None:
        engine = create_db_engine(settings)
        try:
            report = await seed_commerce(engine, generate_commerce(CommerceConfig()))
        finally:
            await engine.dispose()
        typer.echo(f"Seeded: {report}")

    asyncio.run(_run())
