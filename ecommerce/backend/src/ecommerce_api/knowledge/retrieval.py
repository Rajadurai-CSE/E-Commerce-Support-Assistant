"""Local MiniLM embedding/reranking and deterministic BM25 rank fusion."""

import hashlib
import math
import re
from functools import lru_cache
from threading import Lock
from typing import Protocol

import numpy as np
from ecommerce_guardrails import redact_payment
from rank_bm25 import BM25Okapi

from ecommerce_api.config import Settings

DIMENSIONS = 384
PREPROCESSING_VERSION = "payment-nfkc-v1"
STOP_WORDS = frozenset(
    "a an and are as at be been but by can could do does for from had has have "
    "how i if in is it me my of on or our that the their there these this to "
    "was were what when where which who why will with would you your please "
    "tell explain information details question know understand policy policies "
    "product products store".split()
)


class RetrievalUnavailable(Exception):
    """Only a safe code crosses the retrieval boundary."""


class RetrievalEngine(Protocol):
    def encode(self, texts: list[str]) -> list[list[float]]: ...
    def rerank(self, query: str, passages: list[str]) -> list[float]: ...


def passage_text(content: str) -> str:
    return redact_payment(content)


def input_hash(content: str) -> str:
    return hashlib.sha256(passage_text(content).encode("utf-8")).hexdigest()


def terms(text: str) -> list[str]:
    return [word for word in re.findall(r"[^\W_]+", text.casefold()) if word not in STOP_WORDS]


@lru_cache(maxsize=8)
def _bm25(corpus: tuple[str, ...]):
    tokens = [terms(value) for value in corpus]
    # BM25 requires a nonempty vocabulary and nonzero average document length.
    return (BM25Okapi(tokens) if any(tokens) else None), tokens


def lexical_ranking(query: str, corpus: tuple[str, ...], limit: int) -> list[int]:
    index, tokens = _bm25(corpus)
    query_terms = terms(query)
    if index is None or not query_terms:
        return []
    scores = index.get_scores(query_terms)
    # Negative BM25 IDF is valid in tiny corpora; include real overlaps regardless of sign.
    matches = [i for i, words in enumerate(tokens) if set(query_terms).intersection(words)]
    return sorted(matches, key=lambda i: (-float(scores[i]), i))[:limit]


def reciprocal_rank_fusion(rankings: list[list[int]], limit: int) -> list[int]:
    scores = {}
    for ranking in rankings:
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))[:limit]


def validate_vectors(vectors, count: int) -> list[list[float]]:
    try:
        array = np.asarray(vectors, dtype=np.float32)
    except (TypeError, ValueError, OverflowError):
        raise RetrievalUnavailable("retrieval_invalid_embeddings") from None
    if array.shape != (count, DIMENSIONS) or not np.isfinite(array).all():
        raise RetrievalUnavailable("retrieval_invalid_embeddings")
    norms = np.linalg.norm(array.astype(np.float64), axis=1, keepdims=True)
    if np.any(norms < 1e-8):
        raise RetrievalUnavailable("retrieval_invalid_embeddings")
    array = (array / norms).astype(np.float32)
    return array.tolist()


@lru_cache(maxsize=4)
def _faiss_index(matrix_bytes: bytes, count: int):
    import faiss

    # The key contains the complete ordered matrix. Changed vectors or eligible
    # membership create a new index; readers only see completely built indexes.
    matrix = np.frombuffer(matrix_bytes, dtype=np.float32).reshape(count, DIMENSIONS)
    index = faiss.IndexFlatIP(DIMENSIONS)
    index.add(matrix)
    return index


def semantic_ranking(query_vector, vectors, limit: int) -> list[int]:
    """Exact cosine search over an already authorized, current-policy subset."""
    if not vectors or limit <= 0:
        return []
    matrix = np.asarray(validate_vectors(vectors, len(vectors)), dtype=np.float32)
    query = np.asarray(validate_vectors([query_vector], 1), dtype=np.float32)
    try:
        index = _faiss_index(matrix.tobytes(), len(matrix))
        _scores, positions = index.search(query, min(limit, len(matrix)))
        return [int(position) for position in positions[0] if position >= 0]
    except Exception:
        raise RetrievalUnavailable("retrieval_faiss_unavailable") from None


class LocalModels:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._encoder = self._reranker = None
        self._lock = Lock()

    def _load(self):
        if self._encoder is not None:
            return
        try:
            import torch
            from sentence_transformers import CrossEncoder, SentenceTransformer

            options = {
                "cache_folder": self.settings.retrieval_cache_dir,
                "device": "cpu",
                "local_files_only": True,
                "trust_remote_code": False,
            }
            encoder = SentenceTransformer(
                self.settings.retrieval_embedding_model,
                revision=self.settings.retrieval_embedding_revision,
                model_kwargs={"use_safetensors": True},
                **options,
            )
            reranker = CrossEncoder(
                self.settings.retrieval_reranker_model,
                revision=self.settings.retrieval_reranker_revision,
                activation_fn=torch.nn.Identity(),
                model_kwargs={"use_safetensors": True},
                **options,
            )
            encoder.eval()
            reranker.model.eval()
            self._encoder, self._reranker = encoder, reranker
        except Exception:
            raise RetrievalUnavailable("retrieval_models_not_ready") from None

    def encode(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            self._load()
            tokenizer = self._encoder.tokenizer
            for value in texts:
                ids = tokenizer(value, truncation=False)["input_ids"]
                if len(ids) > self._encoder.max_seq_length:
                    raise RetrievalUnavailable("retrieval_embedding_input_too_large")
            try:
                result = self._encoder.encode(
                    texts, batch_size=16, normalize_embeddings=True, show_progress_bar=False
                )
                return validate_vectors(result, len(texts))
            except RetrievalUnavailable:
                raise
            except Exception:
                raise RetrievalUnavailable("retrieval_embedding_failed") from None

    def rerank(self, query: str, passages: list[str]) -> list[float]:
        with self._lock:
            self._load()
            tokenizer = self._reranker.tokenizer
            maximum = min(self._reranker.max_length or 512, 512)
            for passage in passages:
                if len(tokenizer(query, passage, truncation=False)["input_ids"]) > maximum:
                    raise RetrievalUnavailable("retrieval_reranker_input_too_large")
            try:
                values = self._reranker.predict(
                    [(query, value) for value in passages], batch_size=8, show_progress_bar=False
                ).tolist()
                if len(values) != len(passages) or not all(
                    math.isfinite(value) for value in values
                ):
                    raise ValueError("Invalid reranker scores")
                return [float(value) for value in values]
            except Exception:
                raise RetrievalUnavailable("retrieval_reranking_failed") from None


@lru_cache(maxsize=2)
def _models(
    embedding: str, embedding_revision: str, reranker: str, reranker_revision: str, cache_dir: str
) -> LocalModels:
    return LocalModels(
        Settings(
            retrieval_embedding_model=embedding,
            retrieval_embedding_revision=embedding_revision,
            retrieval_reranker_model=reranker,
            retrieval_reranker_revision=reranker_revision,
            retrieval_cache_dir=cache_dir,
        )
    )


def get_models(settings: Settings) -> LocalModels:
    return _models(
        settings.retrieval_embedding_model,
        settings.retrieval_embedding_revision,
        settings.retrieval_reranker_model,
        settings.retrieval_reranker_revision,
        settings.retrieval_cache_dir,
    )
