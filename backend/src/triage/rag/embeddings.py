"""Text embedders.

- ``GeminiEmbedder``: production, Gemini embeddings through LiteLLM, with distinct task
  types for documents and queries (asymmetric retrieval).
- ``HashingEmbedder``: deterministic, offline, free. Used by tests and to run the whole
  pipeline without an API key. Not semantic: it only captures word overlap.

All vectors are L2-normalised: Gemini only normalises full-size (3072-d) outputs.
"""

import hashlib
import itertools
import math
import re
from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Final, Protocol

import litellm
from pydantic import SecretStr

from triage.config import Settings
from triage.errors import ExternalServiceError
from triage.logging import get_logger
from triage.rag.constants import EMBEDDING_DIMENSIONS

_BATCH_SIZE: Final = 50
_TOKEN = re.compile(r"\w+", re.UNICODE)

logger = get_logger(__name__)


class Embedder(Protocol):
    @property
    def model_id(self) -> str:
        """Identifies the vector space; changing it forces re-indexing."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


def l2_normalize(vector: Sequence[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0:
        return [0.0 for _ in vector]
    return [x / norm for x in vector]


class GeminiEmbedder:
    def __init__(
        self,
        *,
        model: str,
        api_key: SecretStr | None,
        dimensions: int = EMBEDDING_DIMENSIONS,
        timeout_s: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        if api_key is None:
            msg = "GEMINI_API_KEY is not set; add it to .env (see .env.example)"
            raise ExternalServiceError(msg)
        self._model = model
        self._api_key = api_key
        self._dimensions = dimensions
        self._timeout_s = timeout_s
        self._max_retries = max_retries

    @property
    def model_id(self) -> str:
        return f"{self._model}@{self._dimensions}"

    async def _embed(self, texts: Sequence[str], task_type: str) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH_SIZE):
            batch = list(texts[start : start + _BATCH_SIZE])
            try:
                response: Any = await litellm.aembedding(
                    model=self._model,
                    input=batch,
                    dimensions=self._dimensions,
                    task_type=task_type,
                    api_key=self._api_key.get_secret_value(),
                    timeout=self._timeout_s,
                    num_retries=self._max_retries,
                )
            except Exception as exc:
                msg = f"Embedding request failed ({type(exc).__name__})"
                raise ExternalServiceError(msg, details={"model": self._model}) from exc
            data = sorted(response.data, key=lambda item: item["index"])
            if len(data) != len(batch):
                msg = f"Expected {len(batch)} embeddings, got {len(data)}"
                raise ExternalServiceError(msg)
            for item in data:
                vector = item["embedding"]
                if len(vector) != self._dimensions:
                    msg = f"Expected {self._dimensions}-d embeddings, got {len(vector)}"
                    raise ExternalServiceError(msg)
                vectors.append(l2_normalize(vector))
        logger.debug("embedded", count=len(texts), task_type=task_type, model=self._model)
        return vectors

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return await self._embed(texts, "RETRIEVAL_DOCUMENT")

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return await self._embed(texts, "RETRIEVAL_QUERY")

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_queries([text]))[0]


class HashingEmbedder:
    """Feature hashing of lower-cased words and word bigrams into a fixed-size vector."""

    def __init__(self, dimensions: int = EMBEDDING_DIMENSIONS) -> None:
        self._dimensions = dimensions

    @property
    def model_id(self) -> str:
        return f"hashing-v1@{self._dimensions}"

    def _vector(self, text: str) -> list[float]:
        words = [w.lower() for w in _TOKEN.findall(text)]
        features = words + [f"{a} {b}" for a, b in itertools.pairwise(words)]
        vector = [0.0] * self._dimensions
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self._dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign
        return l2_normalize(vector)

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    async def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class EmbedderKind(StrEnum):
    GEMINI = "gemini"
    HASHING = "hashing"


def build_embedder(kind: EmbedderKind, settings: Settings) -> Embedder:
    if kind is EmbedderKind.HASHING:
        return HashingEmbedder()
    return GeminiEmbedder(
        model=settings.embedding_model,
        api_key=settings.gemini_api_key,
        timeout_s=settings.llm_timeout_s,
        max_retries=settings.llm_max_retries,
    )
