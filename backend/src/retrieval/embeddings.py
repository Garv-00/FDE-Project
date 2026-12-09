"""Embedding providers for vector search. Chosen by EMBEDDING_PROVIDER; "none" (default) means keyword search only.

  ollama  local Ollama server, POST {base}/api/embed  (free; e.g. `ollama pull nomic-embed-text`)
  openai  any OpenAI-compatible POST {base}/embeddings with an API key (OpenAI, Voyage-compatible gateways, vLLM, ...)

Every provider: batch in, one float list per text out, a timeout, and EmbeddingUnavailable on any failure so callers
fall back to keyword search instead of failing the request."""

import httpx

from settings import Settings


class EmbeddingUnavailable(Exception):
    pass


class OllamaEmbedder:
    def __init__(self, base_url: str, model: str):
        self.base, self.model = base_url.rstrip("/"), model

    def embed(self, texts: list[str], timeout: float = 60) -> list[list[float]]:
        try:
            r = httpx.post(f"{self.base}/api/embed", json={"model": self.model, "input": texts}, timeout=timeout)
            r.raise_for_status()
            return r.json()["embeddings"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise EmbeddingUnavailable(f"ollama embeddings failed: {type(e).__name__}") from None


class OpenAICompatibleEmbedder:
    def __init__(self, base_url: str, model: str, api_key: str):
        self.base, self.model, self.key = base_url.rstrip("/"), model, api_key

    def embed(self, texts: list[str], timeout: float = 60) -> list[list[float]]:
        try:
            r = httpx.post(f"{self.base}/embeddings", json={"model": self.model, "input": texts}, timeout=timeout,
                           headers={"Authorization": f"Bearer {self.key}"})
            r.raise_for_status()
            return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise EmbeddingUnavailable(f"embeddings API failed: {type(e).__name__}") from None


def make_embedder(s: Settings):
    """The configured embedder, or None (keyword search only)."""
    kind = s.embedding_provider.lower()
    if kind == "none" or not s.embedding_model:
        return None
    if kind == "ollama":
        return OllamaEmbedder(s.embedding_base_url or "http://127.0.0.1:11434", s.embedding_model)
    if kind == "openai":
        if s.embedding_api_key is None:
            return None  # no key yet: keyword only (the docs say which key to add)
        return OpenAICompatibleEmbedder(s.embedding_base_url or "https://api.openai.com/v1", s.embedding_model,
                                        s.embedding_api_key.get_secret_value())
    raise ValueError(f"unknown EMBEDDING_PROVIDER {s.embedding_provider!r} (none | ollama | openai)")


def literal(v: list[float]) -> str:
    """pgvector text form, sent as a parameter and cast with ::vector (no extra Python package needed)."""
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"
