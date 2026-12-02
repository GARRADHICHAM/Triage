import math
from typing import Any

import pytest
from pydantic import SecretStr

from triage.errors import ExternalServiceError
from triage.rag.embeddings import GeminiEmbedder, HashingEmbedder, l2_normalize


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_l2_normalize() -> None:
    assert l2_normalize([3.0, 4.0]) == pytest.approx([0.6, 0.8])
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]


async def test_hashing_embedder_is_deterministic_normalized_and_lexical() -> None:
    embedder = HashingEmbedder(dimensions=256)

    a, b, c = await embedder.embed_documents(
        ["where is my parcel", "where is my parcel please", "reset my password"]
    )

    assert a == (await embedder.embed_queries(["where is my parcel"]))[0]
    assert math.isclose(sum(x * x for x in a), 1.0)
    assert _cosine(a, b) > _cosine(a, c)
    assert embedder.model_id == "hashing-v1@256"


class _FakeLiteLLM:
    def __init__(self, dims: int = 4, *, fail: bool = False) -> None:
        self.dims = dims
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.fail:
            raise TimeoutError("provider timeout")
        data = [
            {"index": i, "embedding": [float(i + 1)] + [0.0] * (self.dims - 1)}
            for i in range(len(kwargs["input"]))
        ]
        return type("Response", (), {"data": list(reversed(data))})()


def _gemini(dims: int = 4) -> GeminiEmbedder:
    return GeminiEmbedder(model="gemini/test-embed", api_key=SecretStr("k-123"), dimensions=dims)


async def test_gemini_embedder_batches_and_sets_task_types(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeLiteLLM()
    monkeypatch.setattr("triage.rag.embeddings.litellm.aembedding", fake)

    vectors = await _gemini().embed_documents([f"text {i}" for i in range(120)])
    query = await _gemini().embed_query("where is my order")

    assert len(vectors) == 120
    assert [len(c["input"]) for c in fake.calls[:3]] == [50, 50, 20]
    assert {c["task_type"] for c in fake.calls[:3]} == {"RETRIEVAL_DOCUMENT"}
    assert fake.calls[-1]["task_type"] == "RETRIEVAL_QUERY"
    assert all(c["dimensions"] == 4 and c["api_key"] == "k-123" for c in fake.calls)
    assert vectors[0] == pytest.approx([1.0, 0.0, 0.0, 0.0])  # normalized, order restored
    assert query == pytest.approx([1.0, 0.0, 0.0, 0.0])


async def test_gemini_embedder_wraps_provider_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triage.rag.embeddings.litellm.aembedding", _FakeLiteLLM(fail=True))

    with pytest.raises(ExternalServiceError, match="TimeoutError"):
        await _gemini().embed_query("hello")


async def test_gemini_embedder_rejects_wrong_dimensions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triage.rag.embeddings.litellm.aembedding", _FakeLiteLLM(dims=3))

    with pytest.raises(ExternalServiceError, match="4-d"):
        await _gemini(dims=4).embed_query("hello")


def test_gemini_embedder_requires_a_key() -> None:
    with pytest.raises(ExternalServiceError, match="GEMINI_API_KEY"):
        GeminiEmbedder(model="gemini/test-embed", api_key=None)
