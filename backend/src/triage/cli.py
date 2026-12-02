"""Command-line entry point: ``uv run triage --help``."""

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from triage.config import get_settings
from triage.data.bitext import LOCAL_FILENAME, download_bitext
from triage.data.commerce import CommerceConfig, generate_commerce
from triage.data.io import read_jsonl
from triage.data.pipeline import GOLDEN_FILENAME, BuildOptions, build_splits, write_splits
from triage.data.seed import seed_commerce
from triage.data.tickets import TicketRecord
from triage.db.engine import create_db_engine
from triage.db.session import create_session_factory
from triage.evaluation.retrieval import evaluate_retrieval, relevance_from_kb, render_markdown
from triage.logging import configure_logging
from triage.rag.documents import load_knowledge_base
from triage.rag.embeddings import EmbedderKind, build_embedder
from triage.rag.ingest import ingest_knowledge_base
from triage.rag.retrieval import HybridRetriever

app = typer.Typer(no_args_is_help=True, help="Triage operational commands.")
data_app = typer.Typer(no_args_is_help=True, help="Dataset preparation.")
db_app = typer.Typer(no_args_is_help=True, help="Database utilities.")
kb_app = typer.Typer(no_args_is_help=True, help="Knowledge base (RAG) indexing.")
eval_app = typer.Typer(no_args_is_help=True, help="Offline evaluations on the golden set.")
app.add_typer(data_app, name="data")
app.add_typer(db_app, name="db")
app.add_typer(kb_app, name="kb")
app.add_typer(eval_app, name="eval")

EmbedderOption = Annotated[
    EmbedderKind,
    typer.Option(help="gemini (needs GEMINI_API_KEY) or hashing (offline, not semantic)."),
]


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


@kb_app.command("ingest")
def kb_ingest(embedder: EmbedderOption = EmbedderKind.GEMINI) -> None:
    """Index data/kb into Postgres. Only new or changed documents are re-embedded."""
    settings = get_settings()
    documents = load_knowledge_base(settings.data_dir / "kb")

    async def _run() -> None:
        engine = create_db_engine(settings)
        try:
            report = await ingest_knowledge_base(
                create_session_factory(engine), documents, build_embedder(embedder, settings)
            )
        finally:
            await engine.dispose()
        typer.echo(f"Indexed: {report}")

    asyncio.run(_run())


@eval_app.command("retrieval")
def eval_retrieval(
    embedder: EmbedderOption = EmbedderKind.GEMINI,
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
) -> None:
    """Hit@k / MRR of vector, keyword and hybrid search on the golden set (run kb ingest first)."""
    settings = get_settings()
    tickets = read_jsonl(settings.data_dir / "eval" / GOLDEN_FILENAME, TicketRecord)
    relevant = relevance_from_kb(load_knowledge_base(settings.data_dir / "kb"))

    async def _run() -> str:
        engine = create_db_engine(settings)
        try:
            emb = build_embedder(embedder, settings)
            retriever = HybridRetriever(create_session_factory(engine), emb)
            report = await evaluate_retrieval(retriever, emb, tickets, relevant)
        finally:
            await engine.dispose()
        return render_markdown(report, dataset=f"{GOLDEN_FILENAME} ({len(tickets)} tickets)")

    markdown = asyncio.run(_run())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)
