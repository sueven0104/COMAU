"""只读验证自由查询。在 quotes 目录运行 python -m scripts.verify_free。"""
from collections import Counter, defaultdict
from contextlib import closing
import json
import logging
from pathlib import Path
import sqlite3
from unittest.mock import patch

from app import db, masking, pricing
from app.query import chat, free, home, retriever
from app.web import server
from scripts.verify_scope import matches_topic


def verify(conn):
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("BEGIN")
    meta = server.api_meta()
    conn.execute("CREATE TEMP TABLE snapshot AS " + db.ALL_ITEMS_SQL)
    conn.execute("CREATE INDEX temp.p ON snapshot(lower(coalesce(nullif(item_project,''),project_code)), lower(category))")
    fields = {"supplier": "供应商", "model": "物料号", "brand": "品牌",
              "product_name": "品名", "spec": "规格", "category": "品类"}
    for col in fields:
        conn.execute(f"CREATE INDEX temp.idx_{col} ON snapshot(lower({col}))")
    conn.execute("CREATE INDEX temp.d ON snapshot(quote_date)")
    conn.execute("CREATE INDEX temp.cd ON snapshot(lower(category), quote_date)")
    conn.execute("ANALYZE temp")
    source = {}
    totals = Counter()
    pairs, topics, projects, by_status, combined = (defaultdict(set) for _ in range(5))
    for raw in conn.execute("SELECT * FROM snapshot"):
        r = dict(raw)
        uid = r["uid"]
        source[uid] = r
        p = r["item_project"] or r["project_code"]
        if p not in meta["project_categories"]:
            continue
        cat = r["category"]
        # 与界面一致：空状态也属于“未标注”，全库验证要覆盖这一口径。
        status = r["price_status"] or "未标注"
        projects[p].add(uid)
        pairs[p, cat].add(uid)
        if matches_topic(r):
            topics[p, cat].add(uid)
        by_status[p, cat, status].add(uid)
        if r["supplier"] and r["quote_date"]:
            combined[p, cat, retriever._sql_lower(r["supplier"]), r["quote_date"][:4], status].add(uid)
    assert sum(meta["counts"].values()) == len(source)
    assert {k: len(v) for k, v in pairs.items()} == {
        (p, cat): n for p, counts in meta["project_category_counts"].items() for cat, n in counts.items()}
    render = home.render

    def check_pages(prepared, action, scope, privacy, page):
        seen = set()
        pages = max(1, (len(expected) + home.PAGE_SIZE - 1) // home.PAGE_SIZE)
        for i in range(pages):
            result = render(prepared, action, scope, privacy, i)
            text, overview, groups, shown, selected = result
            if i == 0:
                first = result
            assert overview["page"] == i and overview["pages"] == pages, question
            assert len(shown) == len(selected) == min(home.PAGE_SIZE, len(expected) - i * home.PAGE_SIZE), question
            for cite in chat._citations(shown, selected):
                uid = cite["key"]
                assert uid in expected and uid not in seen and cite["model_citation"] in text, (question, uid)
                orig = source[uid]
                assert cite["unit_price"] == (orig["unit_price"] if pricing.has_price(orig) else None)
                assert cite["source_path"] == orig["source_path"] and cite["source_location"] == orig["source_location"]
                seen.add(uid)
            totals["pages"] += 1
        assert seen == expected, (question, len(expected), len(seen))
        totals["source_checks"] += len(seen)
        return first

    def cases():
        for (p, cat), ids in pairs.items():
            label = meta["category_labels"][cat]
            # 引号中的品类是完整字段值，直接问整机则排除配件。
            yield "pair", f"请列出项目「{p}」里的品类「{label}」的记录", ids
            for q in (f"帮我查一下{p}项目的{label}报价明细", f"{p} 的 {label} 有哪些报价？",
                      f"{p} {label}价格是多少？"):
                yield "pair", q, topics[p, cat]
        for p, ids in projects.items():
            yield "project", f"帮我看看项目「{p}」有哪些采购记录", ids
        for (p, cat, status), ids in by_status.items():
            yield "status", f"列出项目「{p}」品类「{cat}」的{status}明细", ids
        for (p, cat, supplier, year, status), ids in combined.items():
            sup = source[next(iter(ids))]["supplier"]
            yield "combined", f"查一下{year}年项目「{p}」品类「{cat}」供应商「{sup}」的{status}记录", ids
        for field, name in fields.items():
            grouped = defaultdict(set)
            for uid, r in source.items():
                if r[field] and r[field].strip():
                    grouped[retriever._sql_lower(r[field])].add(uid)
            for ids in grouped.values():
                value = source[next(iter(ids))][field]
                yield field, f"查询{name}「{value}」的价格明细", ids
                if field in ("model", "product_name", "spec", "brand"):
                    yield "pasted", f"{name} {value} 报价明细", ids
        dates = defaultdict(set)
        for uid, r in source.items():
            if r["quote_date"]:
                dates[r["quote_date"][:10], r["category"]].add(uid)
        for (day, cat), ids in dates.items():
            yield "date", f"查询{day}的品类「{cat}」价格明细", ids

    # 词表只读一次。整个测试在同一个只读事务中，不需要每条问题都重新检查磁盘时间戳。
    vocab = chat._vocabulary(conn)
    index = free.vocabulary(conn, *vocab)
    with patch.object(db, "ALL_ITEMS_SQL", "SELECT * FROM temp.snapshot"), \
            patch.object(free, "vocabulary", lambda *_: index), patch.object(home, "render", check_pages):
        for question_type, question, expected in cases():
            out = server.api_chat(server.ChatIn(question=question))
            assert out["matched_count"] == len(expected) and bool(out["citations"]) == bool(expected), question
            assert out["selection"]["route"] == "自由提问精确匹配", question
            totals["queries"] += 1
            totals[question_type] += 1
            if totals["queries"] % 5000 == 0:
                print(dict(totals), flush=True)

        class WrongIntent:
            has_embed = False

            def chat(self, system, user):
                # 不限采购对象且只有一条候选时，系统直接生成回答。
                assert system == chat.SYSTEM_ANSWER
                return "单条候选"

            def chat_json(self, system, user):
                if system == chat.SYSTEM_RELEVANCE:
                    n = len(json.loads(user.splitlines()[-1]))
                    return {"uncertain": list(range(1, n + 1))}
                return dict(projects=[p], categories=[cat], keyword=label, price_status="本次报价",
                            date_to="2000-01-01", purchase_type="设备本体")

        # 人为模拟错误日期、臆测状态、重复关键词和候选全被判待核实。
        for p, cat in pairs:
            expected = topics[p, cat]
            label = meta["category_labels"][cat]
            question = f"分析一下{p}项目的{label}报价是否适合作预算"
            saved = []
            out = chat.answer_question(conn, WrongIntent(), question, save_scope=lambda f, _: saved.append(f) or "ok")
            assert out["matched_count"] == len(expected), question
            review = out["selection"]
            if review["target"] == "不限" and review["candidates"] == 1:
                assert len(out["citations"]) == 1 and out["citations"][0]["key"] in expected, question
            else:
                assert not out["citations"], question
            if len(expected) > len(out["citations"]):
                assert len(saved) == 1, question
                raw = chat.answer_question(conn, None, question, raw_scope=saved[0])
                assert raw["citations"] and not raw["groups"] and raw["overview"]["action"] == home.RAW
            else:
                assert not saved, question
            totals["simulated"] += 1
    return dict(totals, rows=len(source), pairs=len(pairs))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("验证时不能禁用断言")
    logging.disable(logging.INFO)
    path = Path(server.CFG["db_path_abs"]).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        with patch.object(server, "get_conn", lambda: conn), patch.object(masking, "_enabled", False), \
                patch.object(server, "get_query_llm", side_effect=AssertionError("意外调用模型")):
            print(json.dumps(verify(conn), ensure_ascii=False))
