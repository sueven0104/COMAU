"""Query adapter shared by the Pyodide worker and native parity tests."""
import json
from dataclasses import fields

from app import masking, routes
from app.ingestion.llm_client import parse_json_loose
from app.query import chat

masking.set_enabled(False)


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class Model:
    has_embed = False

    def __init__(self, host):
        self.host = host

    def chat_json(self, system, user):
        if system == chat.SYSTEM_RELEVANCE:
            op = "review"
        elif system.startswith("把搜索关键词扩展"):
            op = "expand"
        elif system.startswith("从品类列表中"):
            op = "category"
        elif system.startswith(chat.SYSTEM_INTENT.split("{types}")[0]):
            op = "intent"
        else:
            raise ValueError("未注册的查询步骤")
        return parse_json_loose(self.host.modelCall(op, system, user))

    def chat_stream(self, system, user):
        yield self.host.modelCall("answer", system, user)


def ask(payload_json):
    """Accept the local ChatIn JSON plus masked. Emit SSE-compatible events."""
    import js

    payload = json.loads(payload_json)
    body = routes.ChatIn(**{f.name: payload[f.name] for f in fields(routes.ChatIn)
                            if f.name in payload})
    if not body.question.strip():
        raise ValueError("问题不能为空")
    if body.mode not in ("", "directory") or body.status not in (None, "成交价"):
        raise ValueError("查询范围无效")
    masked = payload.get("masked", False) is True
    if masked != masking.is_enabled():
        masking.set_enabled(masked)
        routes._RECENT_SCOPES.clear()

    directory = routes._directory(body)
    if directory is not None:
        js.progress("meta", _json({k: directory[k] for k in ("kind", "matched_count", "masked")}))
        return _json(directory)

    result = chat.answer_question(
        routes.get_conn(), Model(js), body.question, project=body.project,
        category=body.category, status=body.status, page=body.page,
        save_scope=routes._save_scope, raw_scope=routes._raw_scope(body),
        on_meta=lambda meta: js.progress("meta", _json(routes._public_result(meta))),
        on_delta=lambda text: js.progress("delta", _json({"text": text})))
    return _json(routes._public_result(result))
