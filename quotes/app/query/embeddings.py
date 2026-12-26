"""embedding 索引与余弦语义检索（支持 numpy 向量化计算与 CLI 预建索引）。"""
import argparse
import json
import logging
import math
from pathlib import Path

try:
    import numpy as _np
except ImportError:  # pragma: no cover - 极简环境兜底
    _np = None

from .. import db, demo
from ..config import load_config
from ..ingestion.llm_client import LLMClient
from ..logsetup import setup_logging
from . import retriever

log = logging.getLogger(__name__)

# 语义检索最低相似度：库中无相关数据时宁可返回空（走"库中无对应数据"话术），
# 也不把低相关度的无关联条目硬凑给用户
MIN_SCORE = 0.3

# 进程级单位向量缓存：item_id -> (raw_vector_json, unit_vector)
_VEC_CACHE: dict[int, tuple[str, object]] = {}


def _item_text(r) -> str:
    return " | ".join(str(x) for x in
                      (r["category"], r["product_name"], r["spec"], r["brand"]) if x)


def _unit_vector(raw_json: str):
    vals = json.loads(raw_json)
    if _np is not None:
        arr = _np.asarray(vals, dtype=_np.float32)
        norm = float(_np.linalg.norm(arr)) or 1.0
        return arr / norm
    norm = math.sqrt(sum(x * x for x in vals)) or 1.0
    return [x / norm for x in vals]


def _cached_unit(item_id: int, raw_json: str):
    hit = _VEC_CACHE.get(item_id)
    if hit is not None and hit[0] == raw_json:
        return hit[1]
    vec = _unit_vector(raw_json)
    if len(_VEC_CACHE) > 20_000:
        _VEC_CACHE.clear()
    _VEC_CACHE[item_id] = (raw_json, vec)
    return vec


def _is_readonly(conn) -> bool:
    try:
        return bool(conn.execute("PRAGMA query_only").fetchone()[0])
    except Exception:
        return False


def ensure_vectors(conn, client, redact=None, scope=None) -> int:
    if _is_readonly(conn):
        return 0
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
        for item_id, _ in batch:
            _VEC_CACHE.pop(item_id, None)
    return len(pending)


def _cosine(a, b) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a)) or 1.0
    db_ = math.sqrt(sum(y * y for y in b)) or 1.0
    return num / (da * db_)


def _score_rows(qv, rows):
    if _np is not None:
        q = _np.asarray(qv, dtype=_np.float32)
        qnorm = float(_np.linalg.norm(q)) or 1.0
        q = q / qnorm
        vecs = [_cached_unit(r["vector_id"], r["vector"]) for r in rows]
        # 维度一致时走整块矩阵乘法；若库内残留不同维度向量则安全退回逐条计算
        if vecs and all(v.shape == q.shape for v in vecs):
            mat = _np.vstack(vecs)
            return (mat @ q).tolist()
        return [float(_np.dot(q, v)) if v.shape == q.shape else 0.0 for v in vecs]
    qnorm = math.sqrt(sum(x * x for x in qv)) or 1.0
    q = [x / qnorm for x in qv]
    return [sum(x * y for x, y in zip(q, _cached_unit(r["vector_id"], r["vector"]))) for r in rows]


def semantic_search(conn, client, query: str, k=10, min_score=MIN_SCORE, scope=None, redact=None):
    if not getattr(client, "has_embed", True):
        return []
    ensure_vectors(conn, client, redact, scope)
    where, args = retriever._where(scope or retriever.QueryFilter())
    # 只有新版只读路演库记录了逐单配对。两端的品类、品名、规格、品牌一致，
    # 共享报价向量，仍按各自的来源、项目、日期、价格和凭证返回结果。
    join = "JOIN item_vectors iv ON v.origin='quote' AND iv.item_id=v.id "
    if _is_readonly(conn) and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='demo_sap_quotes'").fetchone():
        join = ("LEFT JOIN demo_sap_quotes link ON v.origin='sap' AND link.sap_id=v.id "
                "JOIN item_vectors iv ON iv.item_id=CASE WHEN v.origin='quote' THEN v.id "
                "ELSE link.quote_id END ")
    rows = conn.execute(
        "SELECT v.*,iv.item_id AS vector_id,iv.vector FROM (" + db.ALL_ITEMS_SQL + ") v "
        + join + where, args).fetchall()
    if not rows:
        return []
    qv = client.embed([query])[0]
    scores = _score_rows(qv, rows)
    scored = sorted(
        ({"row": r, "score": s} for r, s in zip(rows, scores)),
        key=lambda x: -x["score"])
    top = [s for s in scored[:k] if s["score"] >= min_score]
    if scored:
        log.debug("语义检索 %r：候选 %d 条，top1 相似度 %.3f（门槛 %.2f）",
                  query, len(rows), scored[0]["score"], min_score)
    log.info("语义检索命中 %d 条（候选 %d，低于门槛已过滤）", len(top), len(rows))
    return [{key: r[key] for key in r.keys() if key not in ("vector", "vector_id")}
            for r in (s["row"] for s in top)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="预建或更新历史报价语义向量索引")
    ap.add_argument("--db", default=None, help="数据库路径（默认取配置 db_path）")
    ap.add_argument("--demo", action="store_true", help="预建当前路演模拟库（demo.db）向量并重新封签")
    args = ap.parse_args(argv)
    if args.demo and args.db:
        print("不能同时指定 --demo 与 --db。", flush=True)
        return 2
    setup_logging()
    cfg = load_config()
    bundle = demo.current() if args.demo else None
    db_path = bundle.database if bundle is not None else (args.db or cfg["db_path_abs"])
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(db_path)
    try:
        client = LLMClient(cfg)
        if not client.has_embed:
            print("未配置向量模型（embed_model / QUOTES_EMBED_MODEL），跳过向量预建。")
            return 1
        updated = ensure_vectors(conn, client)
        total = conn.execute("SELECT COUNT(*) FROM item_vectors").fetchone()[0]
        if bundle is not None:
            # 切回 DELETE 日志模式以清理 -wal/-shm，保证路演只读不可变模式及哈希校验通过
            conn.execute("PRAGMA journal_mode=DELETE")
    finally:
        conn.close()
    if bundle is not None:
        demo.reseal(bundle)
        print(f"路演库语义向量预建并封签完成：本次更新 {updated} 条，库内合计 {total} 条 -> {db_path}")
    else:
        print(f"语义向量预建完成：本次更新 {updated} 条，库内合计 {total} 条 -> {db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
