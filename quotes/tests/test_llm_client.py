from types import SimpleNamespace

import pytest
from app.ingestion.llm_client import (
    FakeLLMClient, LLMClient, LLMError, SplitLLMClient, parse_json_loose)

class _FakeOpenAI:
    """记录 chat / embeddings 请求参数的 OpenAI 替身。"""
    def __init__(self, **kw):
        self.kw, self.calls = kw, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.embeddings = SimpleNamespace(create=self._embed)
    def _create(self, **req):
        self.calls.append(req)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok":1}'))])
    def _embed(self, **req):
        self.calls.append(req)
        return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2]) for _ in req["input"]])

def _cfg(**extra):
    return {"api_key": "k", "base_url": "http://x/v1", "text_model": "m",
            "vision_model": "v", "embed_model": "e", **extra}

def test_chat_sends_configured_extra_body(monkeypatch):
    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    local = LLMClient(_cfg(chat_extra_body={"reasoning_effort": "none"}))
    assert local.chat_json("s", "u") == {"ok": 1}
    assert local.client.calls[-1]["extra_body"] == {"reasoning_effort": "none"}
    assert local.client.calls[-1]["temperature"] == 0

    empty_extra = LLMClient(_cfg(chat_extra_body={}))
    empty_extra.chat("s", "u")
    assert "extra_body" not in empty_extra.client.calls[-1]
    assert empty_extra.client.calls[-1]["temperature"] == 0

    custom = LLMClient(_cfg())  # 非阿里云、非 Azure 的普通端点不注入 extra_body
    custom.chat("s", "u")
    assert "extra_body" not in custom.client.calls[-1]
    assert custom.client.calls[-1]["temperature"] == 0

    aliyun = LLMClient(_cfg(base_url="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"))
    aliyun.chat("s", "u")
    assert aliyun.client.calls[-1]["extra_body"] == {"enable_thinking": False}
    assert aliyun.client.calls[-1]["temperature"] == 0

    azure = LLMClient(_cfg(base_url="https://aicoagents.openai.azure.com/openai/v1"))
    azure.chat("s", "u")
    assert azure.client.calls[-1]["extra_body"] == {"reasoning_effort": "none"}
    assert azure.client.calls[-1]["temperature"] == 0

    azure_think = LLMClient(_cfg(
        base_url="https://aicoagents.openai.azure.com/openai/v1",
        chat_extra_body={"reasoning_effort": "low"}))
    azure_think.chat("s", "u")
    assert azure_think.client.calls[-1]["extra_body"] == {"reasoning_effort": "low"}
    assert "temperature" not in azure_think.client.calls[-1]

    azure_no_extra = LLMClient(_cfg(
        base_url="https://aicoagents.openai.azure.com/openai/v1",
        chat_extra_body={}))
    azure_no_extra.chat("s", "u")
    assert "extra_body" not in azure_no_extra.client.calls[-1]
    assert "temperature" not in azure_no_extra.client.calls[-1]

    # chat_stream 同样遵循端点参数规则并带 stream=True
    def _fake_stream(**req):
        azure.client.calls.append(req)
        return iter([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="hi"))])])
    azure.client.chat.completions.create = _fake_stream
    assert "".join(azure.chat_stream("s", "u")) == "hi"
    assert azure.client.calls[-1]["stream"] is True
    assert azure.client.calls[-1]["extra_body"] == {"reasoning_effort": "none"}
    assert azure.client.calls[-1]["temperature"] == 0

def test_embed_uses_dedicated_endpoint(monkeypatch):
    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    monkeypatch.delenv("QUOTES_EMBED_TIMEOUT", raising=False)
    local = LLMClient(_cfg(embed_base_url="http://localhost:1234/v1", embed_api_key="lm-studio"))
    assert local.embed(["a", "b"]) == [[0.1, 0.2], [0.1, 0.2]]
    assert local.embed_client is not local.client
    assert local.embed_client.kw["base_url"] == "http://localhost:1234/v1"
    assert local.embed_client.kw["api_key"] == "lm-studio"
    assert local.embed_client.kw["timeout"] == LLMClient.EMBED_TIMEOUT == 3
    assert local.embed_client.kw["max_retries"] == 0
    assert local.embed_client.calls[-1] == {"model": "e", "input": ["a", "b"]}
    monkeypatch.setenv("QUOTES_EMBED_TIMEOUT", "15")
    custom_to = LLMClient(_cfg(embed_base_url="http://localhost:1234/v1"))
    assert custom_to.embed_client.kw["timeout"] == 15
    cloud = LLMClient(_cfg())  # 未配置时 embedding 与对话共用同一客户端
    assert cloud.embed_client is cloud.client
    cloud.embed(["q"])
    assert cloud.client.calls[-1]["model"] == "e"

def test_split_client_routes_chat_and_embed():
    chat, embed = FakeLLMClient(chat_responses=["答"]), FakeLLMClient(embed_responses=[[[1.0, 2.0]]])
    split = SplitLLMClient(chat, embed)
    assert split.has_embed is True
    assert split.chat("s", "u") == "答" and not chat.chat_responses
    assert split.embed(["q"]) == [[1.0, 2.0]] and not embed.embed_responses


def test_empty_embed_model_disables_embed(monkeypatch):
    monkeypatch.setattr("openai.OpenAI", _FakeOpenAI)
    client = LLMClient(_cfg(embed_model=""))
    assert client.has_embed is False
    with pytest.raises(LLMError):
        client.embed(["a"])
    split = SplitLLMClient(LLMClient(_cfg()), client)
    assert split.has_embed is False

def test_parse_json_loose_strips_fences():
    assert parse_json_loose('```json\n{"a":1}\n```') == {"a": 1}
    assert parse_json_loose('{"b": 2}') == {"b": 2}

def test_parse_json_loose_with_leading_text():
    assert parse_json_loose('好的，以下是JSON：\n```json\n{"a": 1}\n```\n以上') == {"a": 1}
    assert parse_json_loose('结果 {"b": 2} 完') == {"b": 2}

def test_chat_json_wraps_parse_errors():
    fake = FakeLLMClient(chat_responses=["完全不是JSON"])
    with pytest.raises(LLMError):
        fake.chat_json("s", "u")

def test_fake_chat_json_and_chat():
    fake = FakeLLMClient(chat_responses=[{"items": []}, "纯文本回答"])
    assert fake.chat_json("s", "u") == {"items": []}
    assert fake.chat("s", "u") == "纯文本回答"

def test_fake_raises_when_exhausted():
    fake = FakeLLMClient(chat_responses=[])
    with pytest.raises(LLMError):
        fake.chat_json("s", "u")
