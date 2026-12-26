"""OpenAI 兼容 LLM 客户端（文本/视觉/embedding）+ 测试用 Fake。密钥来自环境变量。"""
import base64
import json
import logging
import os
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

class LLMError(Exception):
    pass

def _image_mime(path) -> str:
    return {".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
        Path(path).suffix.lower(), "image/png")


def _is_aliyun_url(base_url: str) -> bool:
    return "aliyuncs.com" in (base_url or "").lower()


def _is_openai_azure_url(base_url: str) -> bool:
    u = (base_url or "").lower()
    return any(h in u for h in (
        "openai.azure.com",
        "services.ai.azure.com",
        "cognitiveservices.azure.com",
        "api.openai.com",
    ))

def parse_json_loose(text: str) -> dict:
    t = text.strip()
    if t.startswith("```"):
        parts = re.split(r"```", t)
        t = parts[1] if len(parts) > 1 else t
        if t.startswith("json"):
            t = t[4:]
    t = t.strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start == -1 or end == -1:
            raise
        return json.loads(t[start:end + 1])

class LLMClient:
    # 单次调用超时（秒）：大表格（约3万字符 payload）实测需150-160s，留2倍余量；
    # SDK 层 max_retries=1，最坏 720s/文件，防止超大表格 × 重试整夜卡死。
    # 条目多的分件输出可达数百条 JSON，生成时间会超此上限，可用环境变量
    # QUOTES_REQUEST_TIMEOUT 调大（如 900）适配慢服务端
    REQUEST_TIMEOUT = 360
    EMBED_TIMEOUT = 3  # 独立本地向量端点不可用时快速失败跳过，避免阻塞查询

    def __init__(self, cfg: dict):
        if not cfg.get("api_key"):
            raise LLMError("缺少环境变量 QUOTES_API_KEY")
        from openai import OpenAI
        timeout = int(os.environ.get("QUOTES_REQUEST_TIMEOUT", self.REQUEST_TIMEOUT))
        self.client = OpenAI(base_url=cfg["base_url"], api_key=cfg["api_key"],
                             timeout=timeout, max_retries=1)
        # embedding 可指向另一套端点（如本地向量模型）；索引构建与查询向量都走它，保证同一向量空间
        self.embed_client = self.client
        if cfg.get("embed_base_url"):
            embed_timeout = int(os.environ.get("QUOTES_EMBED_TIMEOUT", self.EMBED_TIMEOUT))
            self.embed_client = OpenAI(base_url=cfg["embed_base_url"],
                                       api_key=cfg.get("embed_api_key") or cfg["api_key"],
                                       timeout=embed_timeout, max_retries=0)
        self.text_model = cfg["text_model"]
        self.vision_model = cfg["vision_model"]
        self.embed_model = (cfg.get("embed_model") or "").strip()
        base_url = cfg.get("base_url", "")
        self._is_openai_azure = _is_openai_azure_url(base_url)
        # 关闭思考模式的字段因服务商而异：DashScope 用 enable_thinking，Azure/OpenAI 推理模型用 reasoning_effort
        if cfg.get("chat_extra_body") is not None:
            self.chat_extra_body = dict(cfg["chat_extra_body"])
        elif _is_aliyun_url(base_url):
            self.chat_extra_body = {"enable_thinking": False}
        elif self._is_openai_azure:
            self.chat_extra_body = {"reasoning_effort": "none"}
        else:
            self.chat_extra_body = {}
        log.info("LLM 客户端就绪：text=%s vision=%s embed=%s base_url=%s%s",
                 self.text_model, self.vision_model, self.embed_model or "无", base_url,
                 f" embed_base_url={cfg['embed_base_url']}" if cfg.get("embed_base_url") else "")

    @property
    def has_embed(self) -> bool:
        return bool(self.embed_model)

    def _chat_kwargs(self, model: str, messages: list, stream: bool = False) -> dict:
        kw = {"model": model, "messages": messages}
        if self.chat_extra_body:
            kw["extra_body"] = self.chat_extra_body
        # Azure/OpenAI 推理模型仅在 reasoning_effort="none" 时支持 temperature=0，其余情况交由服务端默认
        if not (self._is_openai_azure and self.chat_extra_body.get("reasoning_effort") != "none"):
            kw["temperature"] = 0
        if stream:
            kw["stream"] = True
        return kw

    def chat(self, system: str, user: str, images=None, *, on_usage=None) -> str:
        content = [{"type": "text", "text": user}]
        for img in images or []:
            b64 = base64.b64encode(Path(img).read_bytes()).decode()
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:{_image_mime(img)};base64,{b64}"}})
        model = self.vision_model if images else self.text_model
        t0 = time.perf_counter()
        log.debug("LLM 请求 model=%s 输入 %d 字符 图片 %d 张",
                  model, len(user), len(images or []))
        try:
            resp = self.client.chat.completions.create(**self._chat_kwargs(
                model, [{"role": "system", "content": system},
                        {"role": "user", "content": content}]))
        except Exception as e:
            log.error("LLM 调用失败 model=%s（耗时 %.1fs）：%s",
                      model, time.perf_counter() - t0, e)
            raise
        if on_usage is not None:
            on_usage(getattr(resp, "usage", None))
        out = resp.choices[0].message.content
        log.debug("LLM 响应 model=%s 输出 %d 字符 耗时 %.1fs",
                  model, len(out or ""), time.perf_counter() - t0)
        return out

    def chat_stream(self, system: str, user: str):
        """流式生成：逐段 yield 文本增量，供 SSE 推送使用。"""
        t0 = time.perf_counter()
        total = 0
        try:
            resp = self.client.chat.completions.create(**self._chat_kwargs(
                self.text_model,
                [{"role": "system", "content": system},
                 {"role": "user", "content": user}],
                stream=True))
            for chunk in resp:
                if not chunk.choices:
                    continue
                text = getattr(chunk.choices[0].delta, "content", None)
                if text:
                    total += len(text)
                    yield text
        except Exception as e:
            log.error("LLM 流式调用失败 model=%s（耗时 %.1fs）：%s",
                      self.text_model, time.perf_counter() - t0, e)
            raise
        log.debug("LLM 流式响应 model=%s 输出 %d 字符 耗时 %.1fs",
                  self.text_model, total, time.perf_counter() - t0)

    def chat_json(self, system: str, user: str, images=None, *, on_usage=None) -> dict:
        try:
            opts = {"on_usage": on_usage} if on_usage is not None else {}
            return parse_json_loose(self.chat(system, user, images, **opts))
        except (json.JSONDecodeError, ValueError) as e:
            log.warning("LLM 返回内容无法解析为 JSON：%s", e)
            raise LLMError(f"LLM 返回内容无法解析为 JSON: {e}") from e

    def embed(self, texts) -> list:
        if not self.embed_model:
            raise LLMError("未配置向量模型（embed_model / QUOTES_EMBED_MODEL）")
        items = list(texts)
        log.debug("embedding %d 段文本 model=%s", len(items), self.embed_model)
        resp = self.embed_client.embeddings.create(model=self.embed_model, input=items)
        return [d.embedding for d in resp.data]

class SplitLLMClient:
    """对话与 embedding 分走两个客户端：查询模型与建库模型不同时，向量仍须由建库模型生成。"""
    def __init__(self, chat: LLMClient, embed: LLMClient):
        self.chat_client, self.embed_client = chat, embed

    @property
    def has_embed(self) -> bool:
        return getattr(self.embed_client, "has_embed", True)

    def chat(self, system: str, user: str, images=None) -> str:
        return self.chat_client.chat(system, user, images)

    def chat_stream(self, system: str, user: str):
        return self.chat_client.chat_stream(system, user)

    def chat_json(self, system: str, user: str, images=None) -> dict:
        return self.chat_client.chat_json(system, user, images)

    def embed(self, texts) -> list:
        return self.embed_client.embed(texts)

class FakeLLMClient:
    """测试替身：按顺序弹出预设响应；Exception 实例则抛出。"""
    has_embed = True

    def __init__(self, chat_responses=(), embed_responses=()):
        self.chat_responses = list(chat_responses)
        self.embed_responses = list(embed_responses)

    def _pop(self):
        if not self.chat_responses:
            raise LLMError("FakeLLM: 预设响应已耗尽")
        r = self.chat_responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def chat(self, system, user, images=None):
        return str(self._pop())

    def chat_stream(self, system, user, images=None):
        text = str(self._pop())
        for i in range(0, len(text), 8):
            yield text[i:i + 8]

    def chat_json(self, system, user, images=None):
        r = self._pop()
        if not isinstance(r, dict):
            raise LLMError("FakeLLM: 该响应不是 dict")
        return r

    def embed(self, texts):
        if not self.embed_responses:
            raise LLMError("FakeLLM: 预设向量已耗尽")
        vs = self.embed_responses.pop(0)
        return [vs[i % len(vs)] for i in range(len(texts))]
