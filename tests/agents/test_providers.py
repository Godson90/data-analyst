from __future__ import annotations

import json

import pytest

from agents.config import agent_config, deployment_name
from agents.providers import (
    BedrockProvider,
    FoundryProvider,
    ModelRequest,
    ModelResponse,
    RecordingProvider,
    ReplayMiss,
    ReplayProvider,
    ScriptedProvider,
    provider_from_env,
    request_key,
    usage_tokens,
)


def make_req(**kw) -> ModelRequest:
    base = {
        "role": "triage", "model": "claude-sonnet-5-5", "system": "be neutral",
        "messages": [{"role": "user", "content": "hello"}], "tools": None,
        "output_schema": None, "effort": "low", "max_tokens": 16000,
    }
    base.update(kw)
    return ModelRequest(**base)


OK = ModelResponse([{"type": "text", "text": "hi"}], "end_turn", {"input_tokens": 3})


def test_request_key_stable_and_changes_with_prompt():
    assert request_key(make_req()) == request_key(make_req())
    assert request_key(make_req()) != request_key(make_req(system="other"))
    assert request_key(make_req()) != request_key(make_req(effort="high"))
    assert len(request_key(make_req())) == 64


def test_replay_miss_raises_never_calls_inner(tmp_path):
    calls = []
    inner = ScriptedProvider(lambda r: calls.append(r) or OK)
    replay = ReplayProvider(tmp_path)
    with pytest.raises(ReplayMiss) as exc:
        replay.complete(make_req())
    assert exc.value.key == request_key(make_req())
    assert calls == []
    assert inner is not None


def test_recording_then_replay_round_trip(tmp_path):
    rec = RecordingProvider(ScriptedProvider(lambda r: OK), tmp_path)
    assert rec.complete(make_req()) == OK
    key = request_key(make_req())
    data = json.loads((tmp_path / f"{key}.json").read_text())
    assert set(data) == {"key", "request", "response"} and data["key"] == key
    assert data["request"]["system"] == "be neutral"
    assert ReplayProvider(tmp_path).complete(make_req()) == OK


def test_recording_writes_nothing_when_inner_fails(tmp_path):
    def boom(r):
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        RecordingProvider(ScriptedProvider(boom), tmp_path).complete(make_req())
    assert list(tmp_path.iterdir()) == []


def test_bedrock_stub_not_implemented():
    with pytest.raises(NotImplementedError, match="Phase 3"):
        BedrockProvider()


def test_usage_tokens_counts_cache_and_missing_fields():
    assert usage_tokens({"input_tokens": 1, "output_tokens": 2,
                         "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4}) == 10
    assert usage_tokens({"output_tokens": 5}) == 5
    assert usage_tokens({}) == 0


class FakeMessages:
    def __init__(self):
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs

        class Block:
            def model_dump(self, **_):
                return {"type": "text", "text": "ok"}

        class Usage:
            def model_dump(self, **_):
                return {"input_tokens": 7, "output_tokens": 2}

        class Msg:
            content = (Block(),)
            stop_reason = "end_turn"
            usage = Usage()

        return Msg()


class FakeClient:
    def __init__(self):
        self.messages = FakeMessages()


def test_foundry_provider_builds_request_without_thinking_or_forced_tool_choice():
    client = FakeClient()
    tools = [{"name": "t", "description": "d", "strict": True,
              "input_schema": {"type": "object", "properties": {}}}]
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    resp = FoundryProvider(client).complete(
        make_req(effort="high", tools=tools, output_schema=schema)
    )
    kwargs = client.messages.kwargs
    assert "thinking" not in kwargs
    assert kwargs["output_config"]["effort"] == "high"
    assert kwargs["output_config"]["format"] == {"type": "json_schema", "schema": schema}
    assert kwargs.get("tool_choice") in (None, {"type": "auto"})
    assert kwargs["tools"] == tools and kwargs["max_tokens"] == 16000
    assert resp.content == [{"type": "text", "text": "ok"}]
    assert resp.stop_reason == "end_turn" and resp.usage["input_tokens"] == 7


def test_foundry_provider_omits_format_and_tools_when_absent():
    client = FakeClient()
    FoundryProvider(client).complete(make_req())
    kwargs = client.messages.kwargs
    assert kwargs["output_config"] == {"effort": "low"}
    assert "tools" not in kwargs


def test_foundry_uses_deployment_name(monkeypatch):
    monkeypatch.setenv("FOUNDRY_DEPLOYMENT_TRIAGE", "my-deploy")
    client = FakeClient()
    FoundryProvider(client).complete(make_req())
    assert client.messages.kwargs["model"] == "my-deploy"


def test_agent_config_defaults_and_overrides(monkeypatch):
    assert agent_config("judge").model == "claude-opus-5-5"
    assert agent_config("judge").effort == "high" and agent_config("judge").max_tokens == 16000
    monkeypatch.setenv("AGENT_MODEL_TRIAGE", "x-model")
    monkeypatch.setenv("AGENT_EFFORT_TRIAGE", "high")
    cfg = agent_config("triage")
    assert (cfg.model, cfg.effort) == ("x-model", "high")
    monkeypatch.delenv("FOUNDRY_DEPLOYMENT_VENDOR", raising=False)
    assert deployment_name("m", "vendor") == "m"


def test_provider_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL_PROVIDER", "replay")
    monkeypatch.setenv("EVAL_RECORDINGS_DIR", str(tmp_path))
    assert isinstance(provider_from_env(), ReplayProvider)
    monkeypatch.setenv("MODEL_PROVIDER", "bogus")
    with pytest.raises(RuntimeError):
        provider_from_env()
    monkeypatch.setenv("MODEL_PROVIDER", "foundry")
    for name in ("ANTHROPIC_FOUNDRY_API_KEY", "ANTHROPIC_FOUNDRY_RESOURCE",
                 "ANTHROPIC_FOUNDRY_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(Exception, match="credentials"):
        provider_from_env()


def test_foundry_max_retries_defaults_and_overrides(monkeypatch):
    from agents.providers import DEFAULT_FOUNDRY_MAX_RETRIES, foundry_max_retries

    monkeypatch.delenv("FOUNDRY_MAX_RETRIES", raising=False)
    assert foundry_max_retries() == DEFAULT_FOUNDRY_MAX_RETRIES == 8
    monkeypatch.setenv("FOUNDRY_MAX_RETRIES", "3")
    assert foundry_max_retries() == 3
    monkeypatch.setenv("FOUNDRY_MAX_RETRIES", "-1")
    assert foundry_max_retries() == 0
    monkeypatch.setenv("FOUNDRY_MAX_RETRIES", "lots")
    assert foundry_max_retries() == 8


def test_foundry_client_gets_retry_count(monkeypatch):
    import anthropic

    seen = {}

    class FakeFoundry:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(anthropic, "AnthropicFoundry", FakeFoundry)
    monkeypatch.setenv("FOUNDRY_MAX_RETRIES", "5")
    FoundryProvider()
    assert seen == {"max_retries": 5}


def test_foundry_entra_uses_token_provider(monkeypatch):
    import anthropic
    import azure.identity as ident

    seen: dict = {}
    creds: list = []

    class FakeFoundry:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    class FakeCredential:
        def __init__(self, **kwargs):
            creds.append(kwargs)

        def get_token(self, *scopes, **kw):
            seen["scopes"] = scopes
            return type("T", (), {"token": "tok", "expires_on": 4_102_444_800})()

    monkeypatch.setattr(anthropic, "AnthropicFoundry", FakeFoundry)
    monkeypatch.setattr(ident, "ManagedIdentityCredential", FakeCredential)
    monkeypatch.setenv("FOUNDRY_AUTH", "entra")
    monkeypatch.setenv("AZURE_CLIENT_ID", "client-1")
    monkeypatch.setenv("FOUNDRY_MAX_RETRIES", "4")
    FoundryProvider()
    assert creds == [{"client_id": "client-1"}]
    assert "api_key" not in seen and seen["max_retries"] == 4
    assert seen["azure_ad_token_provider"]() == "tok"
    assert seen["scopes"] == ("https://cognitiveservices.azure.com/.default",)


def test_foundry_default_auth_is_unchanged(monkeypatch):
    import anthropic

    seen: dict = {}
    monkeypatch.setattr(anthropic, "AnthropicFoundry", lambda **kw: seen.update(kw))
    monkeypatch.delenv("FOUNDRY_AUTH", raising=False)
    FoundryProvider()
    assert "azure_ad_token_provider" not in seen
