"""Wire the agent's dependencies from settings (used by the CLI and the API)."""

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncEngine

from triage.agent.graph import AgentDeps
from triage.agent.orders import SqlOrderLookup
from triage.classification.baseline import BaselineClassifier, BaselineModel
from triage.classification.cascade import DEFAULT_THRESHOLD, CascadeClassifier
from triage.classification.llm_classifier import LlmClassifier
from triage.config import Settings
from triage.db.session import create_session_factory
from triage.guardrails.pii import PiiAnonymizer
from triage.guardrails.pipeline import GuardrailPipeline
from triage.llm.client import create_llm_client
from triage.llm.usage import UsageRecorder
from triage.rag.embeddings import EmbedderKind, build_embedder
from triage.rag.retrieval import HybridRetriever


def baseline_model_path(settings: Settings) -> Path:
    return settings.data_dir / "generated" / "models" / "baseline.joblib"


def build_agent_deps(
    settings: Settings,
    engine: AsyncEngine,
    recorder: UsageRecorder,
    *,
    anonymizer: PiiAnonymizer | None = None,
) -> AgentDeps:
    sessions = create_session_factory(engine)
    llm = create_llm_client(settings, recorder)
    model = BaselineModel.load(baseline_model_path(settings))
    classifier = CascadeClassifier(
        BaselineClassifier(model),
        LlmClassifier(llm),
        threshold=model.cascade_threshold or DEFAULT_THRESHOLD,
    )
    return AgentDeps(
        guardrails=GuardrailPipeline(anonymizer or PiiAnonymizer(), llm),
        classifier=classifier,
        retriever=HybridRetriever(
            sessions,
            build_embedder(
                EmbedderKind.HASHING if settings.llm_offline else EmbedderKind.GEMINI, settings
            ),
            keyword_weight=settings.rag_keyword_weight,
        ),
        orders=SqlOrderLookup(sessions),
        llm=llm,
        clock=settings.now,
    )
