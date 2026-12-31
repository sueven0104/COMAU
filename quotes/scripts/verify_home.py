"""在 quotes 目录运行 python -m scripts.verify_home，只读校验当前模式的数据库。"""
from collections import Counter, defaultdict
from contextlib import closing
import json
import logging
from pathlib import Path
import sqlite3
from unittest.mock import patch

from app import db, masking, pricing
from app.query import chat, home
from app.web import server
from scripts.verify_scope import DEVICE_NAMES, matches_topic


def reference(rows, action):
    """独立构造价格组，核对每组的成员、最低值和最高值。"""
    buckets = defaultdict(list)
    for r in rows:
        kind = r["price_status"]
        if kind not in ("本次报价", "历史报价", "成交价") or not pricing.comparable(r):
            continue
        if action == "各家报价对比" and (kind == "成交价" or not r["supplier"]):
            continue
        if action == "最低成交价是多少" and kind != "成交价":
            continue
        dims = tuple(" ".join((r[k] or "").split()).casefold()
                     for k in ("category", "product_name", "spec", "unit", "currency", "model"))
        if all(dims[:-1]) and r["tax_included"] in (0, 1):
            buckets[kind, r["tax_included"], dims].append(r)
    valid = {}
    for items in buckets.values():
        if action == "各家报价对比" and len({r["supplier"] for r in items}) < 2:
            continue
        if action == "价格区间是多少" and len(items) < 2:
            continue
        prices = [r["unit_price"] for r in items]
        valid[frozenset(r["uid"] for r in items)] = min(prices), max(prices)
    return valid


def verify(conn):
    # 只物化一次生产 SQL 的完整结果，索引和临时表都在内存，避免上万次重扫 SAP。
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("BEGIN")
    meta = server.api_meta()
    conn.execute("CREATE TEMP TABLE snapshot AS " + db.ALL_ITEMS_SQL)
    conn.execute("CREATE INDEX temp.p ON snapshot(lower(coalesce(nullif(item_project,''),project_code)), lower(category))")
    conn.execute("CREATE INDEX temp.c ON snapshot(lower(category))")
    scopes = defaultdict(list)
    origins = Counter(quote=0, sap=0)
    for r in conn.execute("SELECT * FROM snapshot"):
        r = dict(r)
        origins[r["origin"]] += 1
        p = r["item_project"] or r["project_code"]
        cat = r["category"]
        if cat:
            scopes[None, cat].append(r)
        if p and p != "_root" and (r["origin"] == "quote" or r["item_project"] is not None):
            scopes[p, None].append(r)
            if cat:
                scopes[p, cat].append(r)
    assert origins == meta["counts"]
    pairs = {(p, cat): n for p, cats in meta["project_category_counts"].items() for cat, n in cats.items()}
    categories = {r["name"]: r["count"] for r in meta["category_stats"]}
    assert {k: len(v) for k, v in scopes.items() if all(k)} == pairs
    assert {cat: len(v) for (p, cat), v in scopes.items() if not p} == categories
    assert {p for p, cat in scopes if not cat} == set(meta["projects"])
    totals = Counter(projects=len(meta["projects"]), categories=len(categories), pairs=len(pairs),
                     rows=sum(origins.values()), project_rows=sum(pairs.values()))
    cats, _, projects = chat._vocabulary(conn)
    render = home.render

    def check_pages(prepared, action, scope, privacy, page):
        expected = reference(records, action)
        actual = {frozenset(r["uid"] for r in group): (group[0]["unit_price"], group[-1]["unit_price"])
                  for group in prepared[3]}
        assert actual == expected, q
        pages = max(1, (len(records) + home.PAGE_SIZE - 1) // home.PAGE_SIZE)
        seen = set()
        for i in range(pages):
            result = render(prepared, action, scope, privacy, i)
            text, summary, groups, shown, selected = result
            if not i:
                first = result
            assert summary["page"] == i and summary["pages"] == pages, q
            assert len(shown) == min(home.PAGE_SIZE, len(records) - i * home.PAGE_SIZE), q
            assert summary["group_count"] == len(expected), q
            assert summary["statuses"] == statuses, q
            if not records:
                assert "没有找到对应的历史记录" in text, q
            elif action == "最低成交价是多少" and "成交价" not in statuses:
                assert "没有成交记录" in text, q
            assert len(shown) == len(selected) == text.count("[来源:记录 "), q
            for group in groups:
                assert group["min"] == source[group["min_key"]]["unit_price"], q
                assert group["max"] == source[group["max_key"]]["unit_price"], q
            for cite in chat._citations(shown, selected):
                key = cite["key"]
                original = source[key]
                assert key not in seen and cite["model_citation"] in text, q
                seen.add(key)
                assert cite["source_path"] == original["source_path"] and cite["source_location"] == original["source_location"], q
                assert cite["unit_price"] == (original["unit_price"] if pricing.has_price(original) else None), q
        assert seen == source.keys(), q
        totals.update(pages=pages, checked_rows=len(seen), queries=1, price_groups=len(expected))
        return first

    with patch.object(db, "ALL_ITEMS_SQL", "SELECT * FROM temp.snapshot"), patch.object(home, "render", check_pages):
        for (p, cat), rows in sorted(scopes.items(), key=lambda pair: -len(pair[1])):
            device = cat in DEVICE_NAMES
            topic = [r for r in rows if matches_topic(r)] if device else rows
            if p and cat and not any(r["price_status"] == home.DEAL for r in rows):
                totals["no_deal_pairs"] += 1
            for action in home.ACTIONS:
                q = " ".join(x for x in (p, meta["category_labels"].get(cat), action + "？") if x)
                status = "成交价" if action == "最低成交价是多少" else None
                manual = home.resolve(q, projects, cats, None, None, None)
                click = home.resolve(q, projects, cats, p, cat, status)
                assert manual and manual == click, q
                # 设备走自由提问。首页点击显式限定成交价，手输同一问句保留其他价格参考。
                records = [r for r in topic if r["price_status"] == status] if device and status else topic
                source = {r["uid"]: r for r in records}
                statuses = Counter(r["price_status"] or "未标注" for r in records)
                out = server.api_chat(server.ChatIn(question=q, original=q, project=p, category=cat, status=status))
                assert out["matched_count"] == len(records) and bool(out["citations"]) == bool(records), q
                assert out["overview"]["action"] == action, q
                if device:
                    assert out["selection"]["route"] == "自由提问精确匹配", q
            if totals["queries"] % 1500 == 0:
                print(dict(totals), flush=True)
    assert totals["queries"] == len(scopes) * 3
    return totals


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
