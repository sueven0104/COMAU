"""配置加载：默认值 < config.json < .env / 环境变量；密钥只从环境变量或 quotes/.env 读取。"""
import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]  # quotes/

DEFAULTS = {
    "text_model": "gpt-6.1-terra",
    "vision_model": "gpt-6.1-terra",
    "embed_model": "",
    "data_root": "../raw_data/",
    "sap_root": "../SAP/",
    "db_path": "data/quotes.db",
    "confidence_threshold": 0.7,
    "xlsx_max_rows": 400,
    "xlsx_chunk_rows": 220,
    "xlsx_chunk_chars": 30_000,
}

def load_dotenv(path=None) -> None:
    """读取 quotes/.env，仅补充未设置的环境变量（已存在的值优先，不会被覆盖）。"""
    p = Path(path) if path else ROOT / ".env"
    if not p.exists():
        return
    # utf-8-sig：兼容用户编辑器保存 .env 时带上 BOM 的情况
    for raw in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
    log.debug("已载入环境变量文件 %s", p)

def load_config(path=None) -> dict:
    load_dotenv()
    cfg = dict(DEFAULTS)
    p = Path(path) if path else ROOT / "config.json"
    if p.exists():
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
        log.debug("已加载配置文件 %s", p)
    else:
        log.debug("未找到配置文件 %s，使用默认值", p)
    for k in ("text_model", "vision_model", "embed_model"):
        env = os.environ.get(f"QUOTES_{k.upper()}")
        if env:
            cfg[k] = env
    cfg["api_key"] = os.environ.get("QUOTES_API_KEY", "")
    log.debug("API 密钥%s", "已从环境变量读取" if cfg["api_key"] else "未设置（QUOTES_API_KEY）")
    cfg["base_url"] = os.environ.get(
        "QUOTES_BASE_URL", "https://aicoagents.openai.azure.com/openai/v1")
    chat_extra = os.environ.get("QUOTES_CHAT_EXTRA_BODY", "").strip()
    if chat_extra:
        cfg["chat_extra_body"] = json.loads(chat_extra)
    else:
        cfg.setdefault("chat_extra_body", None)
    # 对话查询与 embedding 可各自指向一套端点（如本地模型服务）；未设置时与建库共用同一客户端。
    # 注意：向量索引与查询向量必须出自同一 embed_model，换模型后需清空 item_vectors 重建
    cfg["query_model"] = os.environ.get("QUOTES_QUERY_MODEL", "")
    cfg["query_base_url"] = os.environ.get("QUOTES_QUERY_BASE_URL", "")
    cfg["query_api_key"] = os.environ.get("QUOTES_QUERY_API_KEY", "")
    extra = os.environ.get("QUOTES_QUERY_EXTRA_BODY", "").strip()
    cfg["query_extra_body"] = json.loads(extra) if extra else None
    cfg["embed_base_url"] = os.environ.get("QUOTES_EMBED_BASE_URL", "")
    cfg["embed_api_key"] = os.environ.get("QUOTES_EMBED_API_KEY", "")
    cfg["data_root_abs"] = (ROOT / cfg["data_root"]).resolve()
    cfg["sap_root_abs"] = (ROOT / cfg["sap_root"]).resolve()
    cfg["db_path_abs"] = (ROOT / cfg["db_path"]).resolve()
    return cfg
