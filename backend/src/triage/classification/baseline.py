"""Classic baseline: TF-IDF (word + character n-grams) and logistic regression.

Two models trained on the same features: intent (27 classes) and urgency (3 classes).
Character n-grams make it robust to the typos that fill support tickets.

It is trained on English tickets only, so it declares the languages it supports and the
cascade sends other languages to the LLM.

Artifacts are saved with joblib (pickle): only load files this project produced.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

from triage.classification.types import Classification, ClassifierSource
from triage.data.tickets import TicketRecord
from triage.domain.taxonomy import Intent, Language, Urgency
from triage.errors import DatasetError

MODEL_VERSION = "baseline-v1"


def _features() -> FeatureUnion:
    return FeatureUnion(
        [
            ("words", TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)),
            (
                "chars",
                TfidfVectorizer(
                    analyzer="char_wb", ngram_range=(2, 5), min_df=3, sublinear_tf=True
                ),
            ),
        ]
    )


def _model() -> Pipeline:
    return Pipeline([("features", _features()), ("clf", LogisticRegression(C=10.0, max_iter=2000))])


@dataclass(frozen=True, slots=True)
class BaselinePrediction:
    intent: Intent
    intent_confidence: float
    urgency: Urgency


@dataclass(slots=True)
class BaselineModel:
    intent_model: Pipeline
    urgency_model: Pipeline
    languages: frozenset[Language]
    trained_on: int
    trained_at: str
    version: str = MODEL_VERSION
    cascade_threshold: float | None = None  # set by `triage model train` (dev split)

    @classmethod
    def train(cls, tickets: Sequence[TicketRecord]) -> "BaselineModel":
        if not tickets:
            msg = "Cannot train the baseline on an empty dataset"
            raise DatasetError(msg)
        texts = [t.body for t in tickets]
        intent_model = _model().fit(texts, [t.labels.intent.value for t in tickets])
        urgency_model = _model().fit(texts, [t.labels.urgency.value for t in tickets])
        return cls(
            intent_model=intent_model,
            urgency_model=urgency_model,
            languages=frozenset(Language(t.language) for t in tickets),
            trained_on=len(tickets),
            trained_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )

    def predict(self, texts: Sequence[str]) -> list[BaselinePrediction]:
        intent_proba = self.intent_model.predict_proba(list(texts))
        intent_classes = self.intent_model.classes_
        urgencies = self.urgency_model.predict(list(texts))
        best = np.argmax(intent_proba, axis=1)
        return [
            BaselinePrediction(
                intent=Intent(str(intent_classes[i])),
                intent_confidence=float(intent_proba[row, i]),
                urgency=Urgency(str(urgency)),
            )
            for row, (i, urgency) in enumerate(zip(best, urgencies, strict=True))
        ]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)

    @classmethod
    def load(cls, path: Path) -> "BaselineModel":
        if not path.exists():
            msg = f"Baseline model not found at {path}. Run `triage model train` first."
            raise DatasetError(msg)
        model = joblib.load(path)
        if not isinstance(model, cls):
            msg = f"{path} is not a {cls.__name__}"
            raise DatasetError(msg)
        return model


class BaselineClassifier:
    def __init__(self, model: BaselineModel) -> None:
        self.model = model

    def supports(self, language: Language) -> bool:
        return language in self.model.languages

    async def classify(
        self, text: str, language: Language, *, ticket_ref: str | None = None
    ) -> Classification:
        prediction = self.model.predict([text])[0]
        return Classification(
            intent=prediction.intent,
            urgency=prediction.urgency,
            confidence=prediction.intent_confidence,
            source=ClassifierSource.BASELINE,
        )
