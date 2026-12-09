"""embedding 索引与余弦语义检索（数据量小，直接存 SQLite + Python 计算）。"""
import json
import logging
import math

from .. import db
from . import retriever

log = logging.getLogger(__name__)

# 语义检索最低相似度：库中无相关数据时宁可返回空（走"库中无对应数据"话术），
# 也不把低相关度的无关联条目硬凑给用户
MIN_SCORE = 0.3

def _item_text(r) -> str:
    return " | ".join(str(x) for x in
                      (r["category"], r["product_name"], r["spec"], r["brand"]) if x)

def ensure_vectors(conn, client, redact=None, scope=None):
    where, args = retriever._where(scope or retriever.QueryFilter())
    records = conn.execute(
        "SELECT v.id,v.category,v.product_name,v.spec,v.brand,iv.text AS indexed_text "
        "FROM (" + db.ALL_ITEMS_SQL + ") v LEFT JOIN item_vectors iv ON iv.item_id=v.id "
        + where + " AND v.origin='quote'", args)
    pending = []
    for row in records:
        text = _item_text(row)
        if redact:
            text = redact(text)
        if row["indexed_text"] != text:
            pending.append((row["id"], text))
    for start in range(0, len(pending), 10):
        batch = pending[start:start + 10]
        vectors = client.embed([text for _, text in batch])
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO item_vectors(item_id,text,vector) VALUES(?,?,?)",
                [(item_id, text, json.dumps(vector))
                 for (item_id, text), vector in zip(batch, vectors, strict=True)])


def _cosine(a, b) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a)) or 1.0
    db_ = math.sqrt(sum(y * y for y in b)) or 1.0
    return num / (da * db_)

def semantic_search(conn, client, query: str, k=10, min_score=MIN_SCORE, scope=None, redact=None):
    ensure_vectors(conn, client, redact, scope)
    where, args = retriever._where(scope or retriever.QueryFilter())
    rows = conn.execute(
        "SELECT v.*, iv.vector FROM (" + db.ALL_ITEMS_SQL + ") v "
        "JOIN item_vectors iv ON iv.item_id=v.id " + where + " AND v.origin='quote'",
        args).fetchall()
    if not rows:
        return []
    qv = client.embed([query])[0]
    scored = sorted(
        ({"row": r, "score": _cosine(qv, json.loads(r["vector"]))} for r in rows),
        key=lambda x: -x["score"])
    top = [s for s in scored[:k] if s["score"] >= min_score]
    if scored:
        log.debug("语义检索 %r：候选 %d 条，top1 相似度 %.3f（门槛 %.2f）",
                  query, len(rows), scored[0]["score"], min_score)
    log.info("语义检索命中 %d 条（候选 %d，低于门槛已过滤）", len(top), len(rows))
    return [dict(s["row"]) for s in top]
