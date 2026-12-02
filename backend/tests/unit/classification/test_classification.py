import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from tests.unit.llm.fakes import FakeRouter
from triage.classification.baseline import BaselineClassifier, BaselineModel, BaselinePrediction
from triage.classification.cascade import CascadeClassifier, tune_threshold
from triage.classification.llm_classifier import INTENT_DESCRIPTIONS, LlmClassifier
from triage.classification.routing import Priority, Team, route
from triage.classification.types import Classification, ClassifierSource
from triage.data.tickets import TicketLabels, TicketRecord, TicketSource
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language, Urgency
from triage.domain.tickets import Channel
from triage.errors import DatasetError
from triage.evaluation.classification import (
    Prediction,
    compose_cascade,
    compute_metrics,
    render_markdown,
)
from triage.guardrails.pipeline import GuardrailDecision
from triage.llm.client import LlmClient
from triage.llm.usage import InMemoryUsageRecorder, LlmUsage, ModelTier

SAMPLES = {
    (Intent.TRACK_ORDER, Urgency.MEDIUM): ["where is my order {n}", "track parcel {n} please"],
    (Intent.TRACK_ORDER, Urgency.HIGH): ["where is my order {n}, it is late and I need it today"],
    (Intent.NEWSLETTER_SUBSCRIPTION, Urgency.LOW): ["subscribe me to the newsletter {n}"],
    (Intent.PAYMENT_ISSUE, Urgency.HIGH): ["my card payment failed twice {n}", "payment error {n}"],
}


def _ticket(
    i: int, text: str, intent: Intent, urgency: Urgency, language: Language = Language.EN
) -> TicketRecord:
    return TicketRecord(
        ticket_id=f"T{i}",
        created_at=datetime(2026, 11, 30, tzinfo=UTC),
        channel=Channel.EMAIL,
        language=language,
        customer_ref="CUS-00001",
        customer_email="a@example.com",
        order_number=None,
        template=text,
        body=text,
        labels=TicketLabels(
            category=INTENT_CATEGORY[intent],
            intent=intent,
            urgency=urgency,
            urgency_signals=[],
            pii=[],
        ),
        source=TicketSource(row_index=i, flags="B"),
    )


@pytest.fixture(scope="module")
def model() -> BaselineModel:
    tickets = [
        _ticket(i * 10 + j, text.format(n=i), intent, urgency)
        for i in range(30)
        for j, ((intent, urgency), texts) in enumerate(SAMPLES.items())
        for text in texts
    ]
    return BaselineModel.train(tickets)


def _classification(intent: Intent, urgency: Urgency, confidence: float = 0.9) -> Classification:
    return Classification(intent, urgency, confidence, ClassifierSource.LLM)


# ---------------------------------------------------------------- routing


@pytest.mark.parametrize(
    ("intent", "urgency", "team", "priority"),
    [
        (Intent.TRACK_ORDER, Urgency.MEDIUM, Team.ORDERS_DELIVERY, Priority.P2),
        (Intent.GET_REFUND, Urgency.HIGH, Team.RETURNS_REFUNDS, Priority.P1),
        (Intent.PAYMENT_ISSUE, Urgency.HIGH, Team.BILLING, Priority.P1),
        (Intent.NEWSLETTER_SUBSCRIPTION, Urgency.LOW, Team.ACCOUNTS, Priority.P3),
        (Intent.COMPLAINT, Urgency.HIGH, Team.CUSTOMER_CARE, Priority.P1),
    ],
)
def test_route_allowed_tickets(
    intent: Intent, urgency: Urgency, team: Team, priority: Priority
) -> None:
    decision = route(_classification(intent, urgency), GuardrailDecision.ALLOW)

    assert (decision.team, decision.priority, decision.auto_draft) == (team, priority, True)


@pytest.mark.parametrize(
    ("guardrail", "team"),
    [
        (GuardrailDecision.BLOCK_INJECTION, Team.TRUST_SAFETY),
        (GuardrailDecision.NEEDS_REVIEW, Team.TRUST_SAFETY),
        (GuardrailDecision.OUT_OF_SCOPE, Team.CUSTOMER_CARE),
    ],
)
def test_route_guarded_tickets_never_auto_draft(guardrail: GuardrailDecision, team: Team) -> None:
    decision = route(None, guardrail)

    assert decision.team is team
    assert not decision.auto_draft


# ---------------------------------------------------------------- baseline


def test_baseline_learns_intent_and_urgency(model: BaselineModel) -> None:
    predictions = model.predict(["where is my order 99", "subscribe me to the newsletter 7"])

    assert [p.intent for p in predictions] == [Intent.TRACK_ORDER, Intent.NEWSLETTER_SUBSCRIPTION]
    assert predictions[1].urgency is Urgency.LOW
    assert 0 < predictions[0].intent_confidence <= 1
    assert model.languages == {Language.EN}


def test_baseline_round_trips_and_refuses_foreign_files(
    model: BaselineModel, tmp_path: Path
) -> None:
    path = tmp_path / "m.joblib"
    model.save(path)

    assert BaselineModel.load(path).trained_on == model.trained_on
    with pytest.raises(DatasetError, match="triage model train"):
        BaselineModel.load(tmp_path / "missing.joblib")


def test_baseline_rejects_empty_training_set() -> None:
    with pytest.raises(DatasetError):
        BaselineModel.train([])


# ---------------------------------------------------------------- cascade


class _Spy:
    def __init__(self) -> None:
        self.calls = 0

    async def classify(
        self, text: str, language: Language, *, ticket_ref: str | None = None
    ) -> Classification:
        self.calls += 1
        return _classification(Intent.COMPLAINT, Urgency.HIGH)


async def test_cascade_uses_baseline_when_confident_and_language_supported(
    model: BaselineModel,
) -> None:
    spy = _Spy()
    cascade = CascadeClassifier(BaselineClassifier(model), spy, threshold=0.0)

    local = await cascade.classify("where is my order 3", Language.EN)
    remote = await cascade.classify("où est ma commande", Language.FR)

    assert local.source is ClassifierSource.BASELINE
    assert remote.source is ClassifierSource.LLM
    assert spy.calls == 1


async def test_cascade_falls_back_below_threshold(model: BaselineModel) -> None:
    spy = _Spy()
    cascade = CascadeClassifier(BaselineClassifier(model), spy, threshold=1.01)

    result = await cascade.classify("where is my order 3", Language.EN)

    assert result.source is ClassifierSource.LLM


def test_tune_threshold_picks_lowest_threshold_reaching_target() -> None:
    preds = [
        BaselinePrediction(Intent.TRACK_ORDER, 0.95, Urgency.LOW),
        BaselinePrediction(Intent.TRACK_ORDER, 0.65, Urgency.LOW),  # wrong, low confidence
        BaselinePrediction(Intent.REVIEW, 0.99, Urgency.LOW),
    ]
    truth = [Intent.TRACK_ORDER, Intent.COMPLAINT, Intent.REVIEW]

    threshold, table = tune_threshold(preds, truth, target_accuracy=1.0, candidates=(0.5, 0.7, 0.9))

    assert threshold == 0.7
    assert table[0] == pytest.approx((0.5, 1.0, 2 / 3))
    assert table[1] == pytest.approx((0.7, 2 / 3, 1.0))


# ---------------------------------------------------------------- LLM classifier


async def test_llm_classifier_parses_and_records_usage() -> None:
    router = FakeRouter(
        [json.dumps({"intent": "track_refund", "urgency": "medium", "confidence": 0.8})]
    )
    classifier = LlmClassifier(LlmClient(router, InMemoryUsageRecorder()))

    result = await classifier.classify(
        "où en est mon remboursement ?", Language.FR, ticket_ref="T1"
    )

    assert (result.intent, result.urgency, result.source) == (
        Intent.TRACK_REFUND,
        Urgency.MEDIUM,
        ClassifierSource.LLM,
    )
    assert len(result.usages) == 1
    system = router.calls[0]["messages"][0]["content"]
    assert all(intent.value in system for intent in Intent)
    assert router.calls[0]["model"] == "fast"


def test_every_intent_has_a_description() -> None:
    assert set(INTENT_DESCRIPTIONS) == set(Intent)


# ---------------------------------------------------------------- evaluation


def _prediction(
    i: int,
    truth: tuple[Intent, Urgency],
    got: Classification,
    language: Language = Language.EN,
    latency: float = 10.0,
) -> Prediction:
    return Prediction(f"T{i}", language, "text", truth[0], truth[1], got, latency)


def _usage(cost: str) -> LlmUsage:
    return LlmUsage("classification", ModelTier.FAST, "m", 10, 5, Decimal(cost), 100, True)


def test_metrics_and_cascade_composition() -> None:
    truth = [
        (Intent.TRACK_ORDER, Urgency.HIGH),
        (Intent.REVIEW, Urgency.LOW),
        (Intent.GET_REFUND, Urgency.MEDIUM),
    ]
    baseline = [
        _prediction(
            0,
            truth[0],
            Classification(Intent.TRACK_ORDER, Urgency.HIGH, 0.99, ClassifierSource.BASELINE),
            latency=1,
        ),
        _prediction(
            1,
            truth[1],
            Classification(Intent.COMPLAINT, Urgency.LOW, 0.40, ClassifierSource.BASELINE),
            latency=1,
        ),
        _prediction(
            2,
            truth[2],
            Classification(Intent.GET_REFUND, Urgency.MEDIUM, 0.99, ClassifierSource.BASELINE),
            Language.FR,
            latency=1,
        ),
    ]
    llm = [
        _prediction(
            i,
            t,
            Classification(t[0], t[1], 0.9, ClassifierSource.LLM, (_usage("0.0002"),)),
            latency=500,
        )
        for i, t in enumerate(truth)
    ]

    cascade = compose_cascade(
        baseline, llm, threshold=0.5, baseline_languages=frozenset({Language.EN})
    )

    assert [p.result.source for p in cascade] == [
        ClassifierSource.BASELINE,
        ClassifierSource.LLM,
        ClassifierSource.LLM,
    ]
    assert cascade[1].latency_ms == 501  # baseline tried first, then the LLM
    m = compute_metrics(cascade)
    assert m.intent_accuracy == 1.0
    assert m.llm_share == pytest.approx(2 / 3)
    assert m.cost_per_1000 == Decimal("0.1333")
    assert m.high_urgency_recall == 1.0
    base = compute_metrics(baseline)
    assert base.intent_accuracy == pytest.approx(2 / 3)
    # review vs. complaint: wrong intent, but both are feedback -> same team, routing still right
    assert base.team_accuracy == 1.0
    markdown = render_markdown(
        {"cascade": {"all": m, "en": compute_metrics(cascade[:2])}},
        threshold=0.5,
        tuning_table=[(0.5, 0.9, 1.0)],
        model_info="test",
        errors=[],
    )
    assert "| cascade | 3 | 100.0% |" in markdown
    assert "## FR" in markdown


def test_metrics_require_predictions() -> None:
    with pytest.raises(ValueError, match="No predictions"):
        compute_metrics([])
