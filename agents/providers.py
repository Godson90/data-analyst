"""Model providers. Nothing else in the codebase talks to a model."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from agents.config import deployment_name
from api.audit import canonical_json

USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


@dataclass(frozen=True)
class ModelRequest:
    role: str
    model: str
    system: str
    messages: list[dict]
    tools: list[dict] | None
    output_schema: dict | None
    effort: str
    max_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    content: list[dict]
    stop_reason: str
    usage: dict


class ReplayMiss(Exception):
    def __init__(self, key: str):
        super().__init__(f"no recording for request key {key}")
        self.key = key


class Provider(Protocol):
    def complete(self, req: ModelRequest) -> ModelResponse: ...


def request_body_bytes(req: ModelRequest) -> bytes:
    """The canonical request body the gateway hashes (and sizes for timeout estimates)."""
    body = {
        "model": req.model,
        "system": req.system,
        "messages": req.messages,
        "tools": req.tools,
        "output_schema": req.output_schema,
        "effort": req.effort,
    }
    return canonical_json(body)


def request_key(req: ModelRequest) -> str:
    return hashlib.sha256(request_body_bytes(req)).hexdigest()


def usage_tokens(usage: dict) -> int:
    """input + output + cache creation + cache read; missing or null fields count as 0."""
    return sum(int(usage.get(f) or 0) for f in USAGE_FIELDS)


class ScriptedProvider:
    def __init__(self, responder: Callable[[ModelRequest], ModelResponse]):
        self._responder = responder

    def complete(self, req: ModelRequest) -> ModelResponse:
        return self._responder(req)


class ReplayProvider:
    def __init__(self, directory: str | Path):
        self._dir = Path(directory)

    def complete(self, req: ModelRequest) -> ModelResponse:
        key = request_key(req)
        path = self._dir / f"{key}.json"
        if not path.is_file():
            raise ReplayMiss(key)
        resp = json.loads(path.read_text(encoding="utf-8"))["response"]
        return ModelResponse(resp["content"], resp["stop_reason"], resp["usage"])


class RecordingProvider:
    """Calls ``inner`` and stores the pair on success only."""

    def __init__(self, inner: Provider, directory: str | Path):
        self._inner = inner
        self._dir = Path(directory)

    def complete(self, req: ModelRequest) -> ModelResponse:
        resp = self._inner.complete(req)
        key = request_key(req)
        self._dir.mkdir(parents=True, exist_ok=True)
        record = {
            "key": key,
            "request": asdict(req),
            "response": {
                "content": resp.content,
                "stop_reason": resp.stop_reason,
                "usage": resp.usage,
            },
        }
        (self._dir / f"{key}.json").write_bytes(canonical_json(record))
        return resp


DEFAULT_FOUNDRY_MAX_RETRIES = 8
FOUNDRY_TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"


def foundry_max_retries() -> int:
    """SDK retry count for Foundry calls (``FOUNDRY_MAX_RETRIES``, default 8, never negative)."""
    raw = os.environ.get("FOUNDRY_MAX_RETRIES", "").strip()
    try:
        return max(0, int(raw)) if raw else DEFAULT_FOUNDRY_MAX_RETRIES
    except ValueError:
        return DEFAULT_FOUNDRY_MAX_RETRIES


class FoundryProvider:
    """Anthropic on Azure AI Foundry via ``anthropic.AnthropicFoundry``.

    The SDK itself reads the Foundry credential and resource variables listed in
    the README (Model provider section); missing settings fail with the SDK's own error.
    Rate-limited (429) and overloaded responses are retried by the SDK with backoff that
    honours ``retry-after``; ``FOUNDRY_MAX_RETRIES`` (default 8) sets how many times, so a
    low tokens-per-minute deployment slows a run down instead of failing it.
    """

    def __init__(self, client: Any | None = None):
        if client is None:
            from anthropic import AnthropicFoundry

            if os.environ.get("FOUNDRY_AUTH", "").strip().lower() == "entra":
                # Hosted: the service's managed identity, no stored key (needs the
                # Cognitive Services User role on the Foundry resource).
                from azure.identity import ManagedIdentityCredential, get_bearer_token_provider

                credential = ManagedIdentityCredential(client_id=os.environ["AZURE_CLIENT_ID"])
                client = AnthropicFoundry(
                    azure_ad_token_provider=get_bearer_token_provider(
                        credential, FOUNDRY_TOKEN_SCOPE),
                    max_retries=foundry_max_retries(),
                )
            else:
                client = AnthropicFoundry(max_retries=foundry_max_retries())
        self._client = client

    @staticmethod
    def build_kwargs(req: ModelRequest) -> dict[str, Any]:
        output_config: dict[str, Any] = {"effort": req.effort}
        if req.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": req.output_schema}
        kwargs: dict[str, Any] = {
            "model": deployment_name(req.model, req.role),
            "max_tokens": req.max_tokens,
            "system": req.system,
            "messages": req.messages,
            "output_config": output_config,
        }
        if req.tools:
            kwargs["tools"] = req.tools
        return kwargs

    def complete(self, req: ModelRequest) -> ModelResponse:
        msg = self._client.messages.create(**self.build_kwargs(req))
        return ModelResponse(
            content=[b.model_dump(mode="json", exclude_none=True) for b in msg.content],
            stop_reason=msg.stop_reason or "",
            usage=msg.usage.model_dump(mode="json", exclude_none=True),
        )


class BedrockProvider:
    def __init__(self) -> None:
        raise NotImplementedError("bedrock provider is a Phase 3+ fallback")

    def complete(self, req: ModelRequest) -> ModelResponse:  # pragma: no cover
        raise NotImplementedError("bedrock provider is a Phase 3+ fallback")


def provider_from_env() -> Provider:
    name = os.environ.get("MODEL_PROVIDER", "").strip().lower()
    if name == "foundry":
        return FoundryProvider()
    if name == "replay":
        return ReplayProvider(os.environ.get("EVAL_RECORDINGS_DIR") or "evals/recordings")
    if name == "scripted":
        from agents.scripted import oracle_responder

        return ScriptedProvider(oracle_responder)
    if name == "bedrock":
        return BedrockProvider()
    raise RuntimeError(
        f"MODEL_PROVIDER must be one of foundry|replay|scripted|bedrock, got {name!r}"
    )
