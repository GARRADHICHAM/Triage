"""Command-line entry point: ``uv run triage --help``."""

import asyncio
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from triage.config import get_settings
from triage.data.bitext import LOCAL_FILENAME, download_bitext
from triage.data.commerce import CommerceConfig, generate_commerce
from triage.data.io import read_jsonl, write_jsonl
from triage.data.pipeline import GOLDEN_FILENAME, BuildOptions, build_splits, write_splits
from triage.data.seed import seed_commerce
from triage.data.tickets import TicketBuildConfig, TicketBuilder, TicketRecord
from triage.data.translate import build_french_tickets, select_sources
from triage.db.engine import create_db_engine
from triage.db.session import create_session_factory
from triage.domain.taxonomy import Language
from triage.evaluation.retrieval import evaluate_retrieval, relevance_from_kb, render_markdown
from triage.llm.client import create_llm_client
from triage.llm.usage import DbUsageRecorder, InMemoryUsageRecorder, LlmUsage, ModelTier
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
llm_app = typer.Typer(no_args_is_help=True, help="LLM layer utilities.")
model_app = typer.Typer(no_args_is_help=True, help="Classic (non-LLM) models.")
agent_app = typer.Typer(no_args_is_help=True, help="Support agent (LangGraph).")
worker_app = typer.Typer(no_args_is_help=True, help="Queue worker.")
tickets_app = typer.Typer(no_args_is_help=True, help="Ticket utilities.")
api_app = typer.Typer(no_args_is_help=True, help="HTTP API utilities.")
demo_app = typer.Typer(no_args_is_help=True, help="Demo data (simulated history).")
app.add_typer(data_app, name="data")
app.add_typer(db_app, name="db")
app.add_typer(kb_app, name="kb")
app.add_typer(eval_app, name="eval")
app.add_typer(llm_app, name="llm")
app.add_typer(model_app, name="model")
app.add_typer(agent_app, name="agent")
app.add_typer(worker_app, name="worker")
app.add_typer(tickets_app, name="tickets")
app.add_typer(api_app, name="api")
app.add_typer(demo_app, name="demo")


def _baseline_path(data_dir: Path) -> Path:
    return data_dir / "generated" / "models" / "baseline.joblib"


GOLDEN_FR_FILENAME = "golden_fr.jsonl"


class _TeeRecorder:
    """Records usage in the database and in memory (to print a cost summary)."""

    def __init__(self, *recorders: InMemoryUsageRecorder | DbUsageRecorder) -> None:
        self._recorders = recorders

    async def record(self, usage: LlmUsage) -> None:
        for recorder in self._recorders:
            await recorder.record(usage)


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
    if_empty: Annotated[
        bool, typer.Option(help="Do nothing if the back office already has data (bootstrap jobs).")
    ] = False,
) -> None:
    """Replace customers, products, orders and refunds with the synthetic back office."""
    settings = get_settings()
    if settings.is_deployed and not allow_deployed:
        typer.echo(f"Refusing to seed a {settings.environment} database without --allow-deployed.")
        raise typer.Exit(code=1)

    async def _run() -> None:
        from triage.data.seed import back_office_is_empty

        engine = create_db_engine(settings)
        try:
            if if_empty and not await back_office_is_empty(engine):
                typer.echo("Back office already seeded: nothing to do.")
                return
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


class EvalSplit(StrEnum):
    GOLDEN = "golden"  # report numbers on this one
    GOLDEN_FR = "golden-fr"  # French golden set (make data-translate)
    DEV = "dev"  # tune parameters on this one (6 tickets per intent from the test split)


def _eval_tickets(split: EvalSplit, data_dir: Path) -> tuple[list[TicketRecord], str]:
    if split is EvalSplit.GOLDEN:
        return read_jsonl(data_dir / "eval" / GOLDEN_FILENAME, TicketRecord), GOLDEN_FILENAME
    if split is EvalSplit.GOLDEN_FR:
        path = data_dir / "eval" / GOLDEN_FR_FILENAME
        return read_jsonl(path, TicketRecord), GOLDEN_FR_FILENAME
    test = read_jsonl(data_dir / "generated" / "tickets_test.jsonl", TicketRecord)
    # Different seed from the French set's selection: dev and FR sources rarely overlap.
    return select_sources(test, per_intent=6, seed=7), "dev sample of tickets_test.jsonl"


@eval_app.command("retrieval")
def eval_retrieval(
    embedder: EmbedderOption = EmbedderKind.GEMINI,
    split: Annotated[
        EvalSplit, typer.Option(help="golden to report, dev to tune.")
    ] = EvalSplit.GOLDEN,
    keyword_weight: Annotated[float, typer.Option(min=0.0, max=2.0)] | None = None,
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
) -> None:
    """Hit@k / MRR of vector, keyword and hybrid search (run kb ingest first)."""
    settings = get_settings()
    tickets, dataset = _eval_tickets(split, settings.data_dir)
    relevant = relevance_from_kb(load_knowledge_base(settings.data_dir / "kb"))
    weight = settings.rag_keyword_weight if keyword_weight is None else keyword_weight

    async def _run() -> str:
        engine = create_db_engine(settings)
        try:
            emb = build_embedder(embedder, settings)
            retriever = HybridRetriever(create_session_factory(engine), emb, keyword_weight=weight)
            report = await evaluate_retrieval(retriever, emb, tickets, relevant)
        finally:
            await engine.dispose()
        return render_markdown(
            report, dataset=f"{dataset} ({len(tickets)} tickets), hybrid keyword weight {weight}"
        )

    markdown = asyncio.run(_run())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)


@data_app.command("translate")
def translate(
    per_intent: Annotated[int, typer.Option(min=1, max=20)] = 3,
    concurrency: Annotated[int, typer.Option(min=1, max=16)] = 4,
) -> None:
    """Build the French golden set (data/eval/golden_fr.jsonl) by translating test tickets."""
    settings = get_settings()
    data_dir = settings.data_dir
    test_tickets = read_jsonl(data_dir / "generated" / "tickets_test.jsonl", TicketRecord)
    commerce_config = CommerceConfig()
    sources = select_sources(test_tickets, per_intent=per_intent, seed=commerce_config.seed)
    builder = TicketBuilder(
        generate_commerce(commerce_config),
        TicketBuildConfig(seed=commerce_config.seed + 2),
        language=Language.FR,
    )

    async def _run() -> None:
        engine = create_db_engine(settings)
        memory = InMemoryUsageRecorder()
        try:
            recorder = _TeeRecorder(memory, DbUsageRecorder(create_session_factory(engine)))
            client = create_llm_client(settings, recorder)
            tickets, report = await build_french_tickets(
                client, sources, builder, concurrency=concurrency
            )
        finally:
            await engine.dispose()
        count = write_jsonl(data_dir / "eval" / GOLDEN_FR_FILENAME, tickets)
        typer.echo(f"Wrote {count} French tickets. {report}")
        typer.echo(f"LLM calls: {len(memory.records)}, cost: ${memory.total_cost():.4f}")

    asyncio.run(_run())


@llm_app.command("check")
def llm_check() -> None:
    """Send a tiny prompt to every tier: verifies the key, the models and the price table."""
    settings = get_settings()

    async def _run() -> None:
        memory = InMemoryUsageRecorder()
        client = create_llm_client(settings, memory)
        for tier in ModelTier:
            completion = await client.complete(
                tier,
                [{"role": "user", "content": "Reply with the single word: OK"}],
                purpose="health_check",
            )
            u = completion.usage
            typer.echo(
                f"{tier.value:7} model={u.model} latency={u.latency_ms}ms "
                f"tokens={u.input_tokens}/{u.output_tokens} cost=${u.cost_usd} "
                f"reply={completion.text.strip()[:20]!r}"
            )

    asyncio.run(_run())


@eval_app.command("guardrails")
def eval_guardrails(
    skip_llm: Annotated[bool, typer.Option(help="PII only (local, free).")] = False,
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
) -> None:
    """PII leak/over-masking + injection and scope screening on the evaluation sets."""
    from triage.evaluation.guardrails import (
        GuardrailCase,
        evaluate_pii,
        evaluate_screening,
    )
    from triage.evaluation.guardrails import (
        render_markdown as render_guardrails,
    )
    from triage.guardrails.pii import PiiAnonymizer
    from triage.guardrails.pipeline import GuardrailPipeline

    settings = get_settings()
    eval_dir = settings.data_dir / "eval"
    golden = [
        *read_jsonl(eval_dir / GOLDEN_FILENAME, TicketRecord),
        *read_jsonl(eval_dir / GOLDEN_FR_FILENAME, TicketRecord),
    ]
    test = read_jsonl(settings.data_dir / "generated" / "tickets_test.jsonl", TicketRecord)
    anonymizer = PiiAnonymizer()
    pii_report = evaluate_pii(anonymizer, [*golden, *test])

    screening_report = None
    cost = ""
    if not skip_llm:
        cases = read_jsonl(eval_dir / "guardrails.jsonl", GuardrailCase)

        async def _run() -> None:
            nonlocal screening_report, cost
            memory = InMemoryUsageRecorder()
            pipeline = GuardrailPipeline(anonymizer, create_llm_client(settings, memory))
            screening_report = await evaluate_screening(pipeline, cases, golden)
            cost = f"${memory.total_cost():.4f} ({len(memory.records)} calls)"

        asyncio.run(_run())

    markdown = render_guardrails(pii_report, screening_report, cost=cost)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)


@model_app.command("train")
def model_train() -> None:
    """Train the TF-IDF baseline on the train split and tune the cascade threshold on dev."""
    import time

    from triage.classification.baseline import BaselineModel
    from triage.classification.cascade import tune_threshold

    settings = get_settings()
    train = read_jsonl(settings.data_dir / "generated" / "tickets_train.jsonl", TicketRecord)
    started = time.perf_counter()
    model = BaselineModel.train(train)
    elapsed = time.perf_counter() - started

    dev, _ = _eval_tickets(EvalSplit.DEV, settings.data_dir)
    predictions = model.predict([t.body for t in dev])
    threshold, table = tune_threshold(predictions, [t.labels.intent for t in dev])
    model.cascade_threshold = threshold
    path = _baseline_path(settings.data_dir)
    model.save(path)

    typer.echo(f"Trained on {model.trained_on} tickets in {elapsed:.1f}s -> {path}")
    typer.echo("threshold  coverage  accuracy (dev)")
    for t, coverage, accuracy in table:
        typer.echo(f"{t:>9}  {coverage:>8.1%}  {accuracy:>8.1%}")
    typer.echo(f"Cascade threshold: {threshold}")


@eval_app.command("classification")
def eval_classification(
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
) -> None:
    """Baseline vs. LLM vs. cascade on the EN + FR golden sets."""
    from triage.classification.baseline import BaselineClassifier, BaselineModel
    from triage.classification.llm_classifier import LlmClassifier
    from triage.evaluation.classification import (
        anonymize_all,
        compose_cascade,
        compute_metrics,
        run_classifier,
    )
    from triage.evaluation.classification import (
        render_markdown as render_classification,
    )
    from triage.guardrails.pii import PiiAnonymizer

    settings = get_settings()
    eval_dir = settings.data_dir / "eval"
    golden = [
        *read_jsonl(eval_dir / GOLDEN_FILENAME, TicketRecord),
        *read_jsonl(eval_dir / GOLDEN_FR_FILENAME, TicketRecord),
    ]
    model = BaselineModel.load(_baseline_path(settings.data_dir))
    threshold = model.cascade_threshold or 0.9
    inputs = anonymize_all(PiiAnonymizer(), golden)

    async def _run() -> str:
        from triage.classification.cascade import tune_threshold

        baseline = await run_classifier(BaselineClassifier(model), inputs)
        llm = await run_classifier(
            LlmClassifier(create_llm_client(settings, InMemoryUsageRecorder())), inputs
        )
        cascade = compose_cascade(
            baseline, llm, threshold=threshold, baseline_languages=model.languages
        )
        results = {}
        for name, preds in (
            ("baseline (TF-IDF)", baseline),
            ("llm (fast tier)", llm),
            ("cascade", cascade),
        ):
            results[name] = {"all": compute_metrics(preds)}
            for lang in Language:
                subset = [p for p in preds if p.language is lang]
                if subset:
                    results[name][lang.value] = compute_metrics(subset)
        dev, _ = _eval_tickets(EvalSplit.DEV, settings.data_dir)
        _, table = tune_threshold(
            model.predict([t.body for t in dev]), [t.labels.intent for t in dev]
        )
        errors = [
            p
            for p in cascade
            if p.result.intent != p.true_intent or p.result.urgency != p.true_urgency
        ]
        return render_classification(
            results,
            threshold=threshold,
            tuning_table=table,
            model_info=f"{model.version}, trained on {model.trained_on} tickets "
            f"({', '.join(sorted(lang.value for lang in model.languages))})",
            errors=errors,
        )

    markdown = asyncio.run(_run())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)


def _find_golden_ticket(data_dir: Path, ticket_ref: str) -> TicketRecord:
    eval_dir = data_dir / "eval"
    for name in (GOLDEN_FILENAME, GOLDEN_FR_FILENAME):
        for ticket in read_jsonl(eval_dir / name, TicketRecord):
            if ticket.ticket_id == ticket_ref:
                return ticket
    raise typer.BadParameter(f"{ticket_ref} is not in the golden sets")


def _print_snapshot(snapshot: object) -> None:
    import json as _json

    from triage.agent.service import AgentSnapshot

    assert isinstance(snapshot, AgentSnapshot)  # noqa: S101
    if snapshot.awaiting_review and snapshot.review_payload:
        typer.echo(_json.dumps(snapshot.review_payload, indent=2, ensure_ascii=False, default=str))
        typer.echo(
            f"\n-> awaiting review: triage agent review {snapshot.ticket_ref} --action approve"
        )
    else:
        state = snapshot.state
        typer.echo(f"status={state.get('status')} auto_resolved={state.get('auto_resolved')}")
        typer.echo(state.get("final_reply") or "(no reply sent)")


@agent_app.command("setup")
def agent_setup() -> None:
    """Create the LangGraph checkpoint tables (idempotent)."""
    from triage.agent.service import postgres_checkpointer

    async def _run() -> None:
        async with postgres_checkpointer(get_settings()):
            pass

    asyncio.run(_run())
    typer.echo("Checkpointer tables ready.")


@agent_app.command("run")
def agent_run(
    ticket_ref: Annotated[str, typer.Argument(help="A golden ticket, e.g. TCK-012338")],
) -> None:
    """Run the agent on a golden ticket up to the human review (state saved in Postgres)."""
    from triage.agent.factory import build_agent_deps
    from triage.agent.service import AgentService, TicketInput, postgres_checkpointer
    from triage.llm.usage import DbUsageRecorder

    settings = get_settings()
    ticket = _find_golden_ticket(settings.data_dir, ticket_ref)

    async def _run() -> None:
        engine = create_db_engine(settings)
        try:
            recorder = DbUsageRecorder(create_session_factory(engine))
            async with postgres_checkpointer(settings) as saver:
                service = AgentService.create(build_agent_deps(settings, engine, recorder), saver)
                snapshot = await service.start(
                    TicketInput(
                        ticket.ticket_id,
                        ticket.body,
                        Language(ticket.language),
                        ticket.customer_ref,
                    )
                )
        finally:
            await engine.dispose()
        _print_snapshot(snapshot)

    asyncio.run(_run())


@agent_app.command("review")
def agent_review(
    ticket_ref: str,
    action: Annotated[str, typer.Option(help="approve | edit | reject")],
    reviewer: Annotated[str, typer.Option()] = "cli-reviewer",
    reply: Annotated[str | None, typer.Option(help="Final text, required for edit")] = None,
) -> None:
    """Resume a ticket waiting for review (possibly started hours earlier)."""
    from triage.agent.factory import build_agent_deps
    from triage.agent.graph import ReviewDecision
    from triage.agent.service import AgentService, postgres_checkpointer
    from triage.llm.usage import DbUsageRecorder

    settings = get_settings()
    decision = ReviewDecision.model_validate(
        {"action": action, "reviewer": reviewer, "reply": reply}
    )

    async def _run() -> None:
        engine = create_db_engine(settings)
        try:
            recorder = DbUsageRecorder(create_session_factory(engine))
            async with postgres_checkpointer(settings) as saver:
                service = AgentService.create(build_agent_deps(settings, engine, recorder), saver)
                snapshot = await service.review(ticket_ref, decision)
        finally:
            await engine.dispose()
        _print_snapshot(snapshot)

    asyncio.run(_run())


@eval_app.command("agent")
def eval_agent(
    per_intent: Annotated[int, typer.Option(min=1, max=6)] = 1,
    concurrency: Annotated[int, typer.Option(min=1, max=16)] = 4,
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
) -> None:
    """Run the agent up to review on N golden tickets per intent and language."""
    from langgraph.checkpoint.memory import InMemorySaver

    from triage.agent.factory import build_agent_deps
    from triage.agent.service import AgentService
    from triage.evaluation.agent import evaluate_agent
    from triage.evaluation.agent import render_markdown as render_agent

    settings = get_settings()
    eval_dir = settings.data_dir / "eval"
    tickets = [
        *select_sources(
            read_jsonl(eval_dir / GOLDEN_FILENAME, TicketRecord), per_intent=per_intent, seed=1
        ),
        *select_sources(
            read_jsonl(eval_dir / GOLDEN_FR_FILENAME, TicketRecord), per_intent=per_intent, seed=1
        ),
    ]
    relevant = relevance_from_kb(load_knowledge_base(settings.data_dir / "kb"))

    async def _run() -> str:
        engine = create_db_engine(settings)
        memory = InMemoryUsageRecorder()
        try:
            deps = build_agent_deps(settings, engine, memory)
            results = await evaluate_agent(
                lambda: AgentService.create(deps, InMemorySaver()),
                memory,
                tickets,
                relevant,
                concurrency=concurrency,
            )
        finally:
            await engine.dispose()
        models = (
            f"fast={settings.llm_fast_models[0]}, smart={settings.llm_smart_models[0]} "
            f"(reasoning {settings.llm_reasoning_effort.get('smart', 'default')})"
        )
        return render_agent(results, models=models)

    markdown = asyncio.run(_run())
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)


@worker_app.command("run")
def worker_run(
    concurrency: Annotated[int, typer.Option(min=1, max=32)] = 2,
    exit_when_idle: Annotated[
        bool, typer.Option(help="Stop once the queue is empty (batch / demo mode).")
    ] = False,
) -> None:
    """Process queued tickets until SIGTERM (or until the queue is empty)."""
    from contextlib import AsyncExitStack

    from triage.tickets.factory import build_ticket_service
    from triage.worker.runner import Worker, install_signal_handlers

    settings = get_settings()

    async def _run() -> None:
        stop = asyncio.Event()
        install_signal_handlers(stop)
        engine = create_db_engine(settings)
        try:
            async with AsyncExitStack() as stack:
                service = await build_ticket_service(settings, engine, stack)
                worker = Worker(service, concurrency=concurrency, stop_when_idle=exit_when_idle)
                await worker.run(stop)
        finally:
            await engine.dispose()
        typer.echo(f"Processed {worker.processed} tickets.")

    asyncio.run(_run())


@tickets_app.command("import")
def tickets_import(
    split: Annotated[EvalSplit, typer.Option(help="golden or golden-fr")] = EvalSplit.GOLDEN,
    limit: Annotated[int, typer.Option(min=1, max=500)] = 20,
) -> None:
    """Queue golden tickets (keeping their reference) as if customers had sent them."""
    from datetime import timedelta

    from triage.domain.tickets import Channel
    from triage.tickets.repository import TicketRepository

    settings = get_settings()
    tickets, _ = _eval_tickets(split, settings.data_dir)

    async def _run() -> int:
        engine = create_db_engine(settings)
        repo = TicketRepository(create_session_factory(engine))
        created = 0
        now = settings.now()
        try:
            for i, ticket in enumerate(tickets[:limit]):
                _, new = await repo.create(
                    channel=Channel(ticket.channel),
                    language=Language(ticket.language),
                    sender_email=ticket.customer_email,
                    body=ticket.body,
                    now=now - timedelta(minutes=limit - i),
                    idempotency_key=f"import:{ticket.ticket_id}",
                    ticket_ref=ticket.ticket_id,
                )
                created += new
        finally:
            await engine.dispose()
        return created

    typer.echo(f"Queued {asyncio.run(_run())} new tickets (already imported ones are skipped).")


@api_app.command("openapi")
def api_openapi(
    output: Annotated[Path, typer.Option(help="Where to write the schema (JSON).")],
) -> None:
    """Export the OpenAPI schema (the frontend generates its TypeScript types from it)."""
    import json as _json

    from triage.api.app import create_app
    from triage.config import Environment, Settings

    async def _no_service(*_: object) -> None:
        return None

    # A neutral, local configuration: the schema must not depend on the environment.
    app = create_app(
        Settings(_env_file=None, environment=Environment.LOCAL),
        ticket_service_factory=_no_service,  # type: ignore[arg-type]
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    typer.echo(f"OpenAPI schema written to {output}")


@demo_app.command("simulate")
def demo_simulate(
    days: Annotated[int, typer.Option(min=1, max=180)] = 30,
    per_day: Annotated[int, typer.Option(min=1, max=2000)] = 40,
) -> None:
    """Replace the simulated history (SIM- tickets) used to populate the dashboard."""
    from sqlalchemy import select

    from triage.db.models import Customer
    from triage.demo.simulate import SimulationConfig, generate_history, replace_simulated_history

    settings = get_settings()
    data_dir = settings.data_dir
    english = read_jsonl(data_dir / "generated" / "tickets_test.jsonl", TicketRecord)
    french = read_jsonl(data_dir / "eval" / GOLDEN_FR_FILENAME, TicketRecord)

    async def _run() -> tuple[int, int]:
        engine = create_db_engine(settings)
        sessions = create_session_factory(engine)
        try:
            async with sessions() as session:
                customers = {
                    email.lower(): cid
                    for cid, email in (
                        await session.execute(select(Customer.id, Customer.email))
                    ).all()
                }
            tickets, calls = generate_history(
                english,
                french,
                customers,
                SimulationConfig(now=settings.now(), days=days, tickets_per_day=per_day),
            )
            await replace_simulated_history(sessions, tickets, calls)
        finally:
            await engine.dispose()
        return len(tickets), len(calls)

    tickets, calls = asyncio.run(_run())
    typer.echo(f"Simulated {tickets} tickets and {calls} LLM calls over {days} days (SIM- prefix).")


@demo_app.command("clear")
def demo_clear() -> None:
    """Delete the simulated history (real tickets are kept)."""
    from triage.demo.simulate import clear_simulated_history

    settings = get_settings()

    async def _run() -> None:
        engine = create_db_engine(settings)
        try:
            await clear_simulated_history(create_session_factory(engine))
        finally:
            await engine.dispose()

    asyncio.run(_run())
    typer.echo("Simulated history deleted.")


ANSWER_CASES = "answer_cases.jsonl"
ANSWER_LABELS = "answer_labels.jsonl"


@eval_app.command("answers-generate")
def eval_answers_generate(
    per_intent: Annotated[int, typer.Option(min=1, max=6)] = 2,
    concurrency: Annotated[int, typer.Option(min=1, max=16)] = 4,
) -> None:
    """Run the real agent on golden tickets and save the drafts (data/eval/answer_cases.jsonl)."""
    from langgraph.checkpoint.memory import InMemorySaver

    from triage.agent.factory import build_agent_deps
    from triage.agent.service import AgentService
    from triage.evaluation.answers import generate_cases, sample_tickets

    settings = get_settings()
    eval_dir = settings.data_dir / "eval"
    intent = lambda t: t.labels.intent.value  # noqa: E731
    tickets = [
        *sample_tickets(read_jsonl(eval_dir / GOLDEN_FILENAME, TicketRecord), per_intent, intent),
        *sample_tickets(
            read_jsonl(eval_dir / GOLDEN_FR_FILENAME, TicketRecord), per_intent, intent
        ),
    ]

    async def _run() -> int:
        engine = create_db_engine(settings)
        memory = InMemoryUsageRecorder()
        try:
            service = AgentService.create(
                build_agent_deps(settings, engine, memory), InMemorySaver()
            )
            cases = await generate_cases(service, tickets, concurrency=concurrency)
        finally:
            await engine.dispose()
        write_jsonl(eval_dir / ANSWER_CASES, cases)
        typer.echo(f"LLM cost: ${memory.total_cost():.4f}")
        return len(cases)

    typer.echo(f"Saved {asyncio.run(_run())} answer cases from {len(tickets)} tickets.")


@eval_app.command("answers-judge")
def eval_answers_judge(
    output: Annotated[Path | None, typer.Option(help="Write the Markdown report here.")] = None,
    perturbations_per_kind: Annotated[int, typer.Option(min=0, max=20)] = 6,
    min_pass_rate: Annotated[
        float | None, typer.Option(min=0.0, max=1.0, help="Exit 1 below this pass rate (CI gate).")
    ] = None,
    concurrency: Annotated[int, typer.Option(min=1, max=16)] = 4,
) -> None:
    """Judge the saved drafts, measure the judge on known defects and reference labels."""
    from triage.evaluation.answers import (
        AnswerCase,
        AnswerLabel,
        add_agreement,
        perturb,
        run_judge,
    )
    from triage.evaluation.answers import (
        render_markdown as render_answers,
    )

    settings = get_settings()
    eval_dir = settings.data_dir / "eval"
    cases = read_jsonl(eval_dir / ANSWER_CASES, AnswerCase)
    labels_path = eval_dir / ANSWER_LABELS
    labels = read_jsonl(labels_path, AnswerLabel) if labels_path.exists() else []

    async def _run() -> object:
        memory = InMemoryUsageRecorder()
        client = create_llm_client(settings, memory)
        report = await run_judge(
            client,
            cases,
            perturb(cases, perturbations_per_kind),
            today=settings.now().date().isoformat(),
            concurrency=concurrency,
        )
        report.cost = memory.total_cost()
        add_agreement(report, labels)
        return report

    report = asyncio.run(_run())
    markdown = render_answers(
        report,  # type: ignore[arg-type]
        judge_model=settings.llm_strong_models[0],
        drafter=settings.llm_smart_models[0],
    )
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown, encoding="utf-8")
    typer.echo(markdown)
    pass_rate = report.pass_rate()  # type: ignore[attr-defined]
    if min_pass_rate is not None and pass_rate < min_pass_rate:
        typer.echo(f"FAIL: pass rate {pass_rate:.1%} < {min_pass_rate:.1%}")
        raise typer.Exit(code=1)
