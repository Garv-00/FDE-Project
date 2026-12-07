"""Provider-agnostic language-model access for the agents. The model reads, drafts and explains; it never decides
money or overrides a check (agents validate every output against the evidence they were given).

Providers (LLM_PROVIDER in .env):
  none       default. No model: agents produce deterministic, evidence-only output.
  anthropic  Claude via the official SDK. Key from ANTHROPIC_API_KEY (or an `ant auth login` profile). LLM_MODEL
             defaults to claude-opus-5-5.
  local      any OpenAI-compatible server on this machine (Ollama, vLLM, llama.cpp): LLM_BASE_URL, LLM_MODEL.

Every call has a timeout, bounded retries (the SDK's), a token cap, and a cost estimate charged to the run budget."""

import json
import os
import time
from dataclasses import dataclass

# USD per million tokens (input, output), first-party list prices. Unknown models are charged at the highest rate.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
          "claude-fable-5-2": (8.0, 40.0)}
MAX_PRICE = (10.0, 50.0)


class LlmUnavailable(Exception):
    """No provider configured, or the provider failed: callers fall back to deterministic output."""


@dataclass
class Reply:
    text: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    provider: str
    model: str


class NoProvider:
    name, model = "none", None

    def complete(self, system: str, user: str, max_tokens: int = 1500, timeout: float = 60) -> Reply:
        raise LlmUnavailable("no language model is configured (LLM_PROVIDER=none)")


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, api_key: str | None = None):
        import anthropic

        self.model = model
        self._anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=2, **({"api_key": api_key} if api_key else {}))

    def complete(self, system: str, user: str, max_tokens: int = 1500, timeout: float = 60) -> Reply:
        a = self._anthropic
        try:
            r = self.client.with_options(timeout=timeout).messages.create(
                model=self.model, max_tokens=max_tokens, system=system, output_config={"effort": "low"},
                messages=[{"role": "user", "content": user}])
        except (a.APIStatusError, a.APIConnectionError, a.APITimeoutError) as e:
            raise LlmUnavailable(f"{type(e).__name__}: {getattr(e, 'message', e)}") from None
        if r.stop_reason == "refusal":
            raise LlmUnavailable("the model declined")
        text = "".join(b.text for b in r.content if b.type == "text")
        pin, pout = PRICES.get(self.model, MAX_PRICE)
        cost = (r.usage.input_tokens * pin + r.usage.output_tokens * pout) / 1e6
        return Reply(text, r.usage.input_tokens, r.usage.output_tokens, cost, self.name, self.model)


class LocalProvider:
    """OpenAI-compatible chat endpoint on localhost (local models; no data leaves the machine)."""
    name = "local"

    def __init__(self, base_url: str, model: str):
        self.base_url, self.model = base_url.rstrip("/"), model

    def complete(self, system: str, user: str, max_tokens: int = 1500, timeout: float = 60) -> Reply:
        import httpx

        body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0.1,
                "response_format": {"type": "json_object"},  # every agent prompt asks for one JSON object
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        for attempt in range(3):
            try:
                r = httpx.post(f"{self.base_url}/chat/completions", json=body, timeout=timeout)
                r.raise_for_status()
                d = r.json()
                u = d.get("usage") or {}
                return Reply(d["choices"][0]["message"]["content"] or "", u.get("prompt_tokens", 0),
                             u.get("completion_tokens", 0), 0.0, self.name, self.model)
            except (httpx.HTTPError, KeyError, ValueError) as e:
                if attempt == 2:
                    raise LlmUnavailable(f"local model failed: {type(e).__name__}") from None
                time.sleep(0.5 * 2 ** attempt)


def make_provider():
    """The configured provider. Environment variables win over .env (so tests and containers can override)."""
    from settings import Settings

    try:
        s = Settings()
        kind, model, base = s.llm_provider.lower(), s.llm_model, s.llm_base_url
        key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
    except Exception:  # noqa: BLE001 - no usable settings: environment only
        kind, model, base = os.environ.get("LLM_PROVIDER", "none").lower(), os.environ.get("LLM_MODEL", ""), os.environ.get("LLM_BASE_URL", "")
        key = None
    if kind == "anthropic":
        try:
            return AnthropicProvider(model or "claude-opus-5-5", key)
        except Exception:  # noqa: BLE001 - missing credentials: run without a model, say so in traces
            return NoProvider()
    if kind == "local" and base:
        return LocalProvider(base, model or "llama3.1")
    return NoProvider()


def parse_json(text: str) -> dict:
    """The model is asked for one JSON object; take the first {...} block and parse it, or fail."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in model output")
    return json.loads(text[start:end + 1])
