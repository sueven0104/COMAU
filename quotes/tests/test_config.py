import json
import os
from pathlib import Path
from app import config

def test_defaults_and_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("QUOTES_API_KEY", "sk-test")
    monkeypatch.setenv("QUOTES_BASE_URL", "https://example.com/v1")
    monkeypatch.setenv("QUOTES_TEXT_MODEL", "my-model")
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"db_path": "data/x.db"}), encoding="utf-8")
    cfg = config.load_config(p)
    assert cfg["api_key"] == "sk-test"
    assert cfg["base_url"] == "https://example.com/v1"
    assert cfg["text_model"] == "my-model"      # 环境变量覆盖默认
    assert cfg["db_path_abs"].name == "x.db"     # 相对 quotes 根解析
    # 正式数据目录不进 Git，新检出的项目也应能验证默认路径。
    assert cfg["data_root_abs"] == config.ROOT.parent / "raw_data"


def test_dotenv_fills_only_missing_vars(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("# 注释\nQUOTES_DOTENV_PROBE=abc\nQUOTES_KEEP=from-file\n", encoding="utf-8")
    monkeypatch.delenv("QUOTES_DOTENV_PROBE", raising=False)
    monkeypatch.setenv("QUOTES_KEEP", "from-env")
    config.load_dotenv(env)
    assert os.environ["QUOTES_DOTENV_PROBE"] == "abc"
    assert os.environ["QUOTES_KEEP"] == "from-env"  # 已有环境变量优先

def test_query_model_optional(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "load_dotenv", lambda: None)  # 隔离真实 .env
    for k in ("QUOTES_QUERY_MODEL", "QUOTES_QUERY_BASE_URL",
              "QUOTES_QUERY_API_KEY", "QUOTES_QUERY_EXTRA_BODY",
              "QUOTES_CHAT_EXTRA_BODY", "QUOTES_EMBED_MODEL"):
        monkeypatch.delenv(k, raising=False)
    cfg = config.load_config(tmp_path / "none.json")
    assert cfg["query_model"] == "" and cfg["query_extra_body"] is None and cfg["chat_extra_body"] is None  # 未配置：查询与建库同客户端
    monkeypatch.setenv("QUOTES_QUERY_MODEL", "qwen3.5-9b-32k")
    monkeypatch.setenv("QUOTES_QUERY_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.setenv("QUOTES_QUERY_API_KEY", "ollama")
    monkeypatch.setenv("QUOTES_QUERY_EXTRA_BODY", '{"reasoning_effort":"none"}')
    monkeypatch.setenv("QUOTES_CHAT_EXTRA_BODY", '{"reasoning_effort":"low"}')
    cfg = config.load_config(tmp_path / "none.json")
    assert (cfg["query_model"], cfg["query_base_url"], cfg["query_api_key"]) == (
        "qwen3.5-9b-32k", "http://localhost:11434/v1", "ollama")
    assert cfg["query_extra_body"] == {"reasoning_effort": "none"}
    assert cfg["chat_extra_body"] == {"reasoning_effort": "low"}
    assert cfg["embed_model"] == ""
    assert cfg["text_model"] == config.DEFAULTS["text_model"]  # 建库模型不受影响
