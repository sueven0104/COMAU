"""统一报价测算方案库（SQLite）：同时支持正式版与路演版保存、载入、删除及双方案明细对比。"""
from __future__ import annotations

from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from ..config import ROOT
from .engineering import COMPLEXITY_FACTORS
from .presets import V13_ROWS


def _db_path() -> Path:
    directory = ROOT.parent / "outputs" / "报价测算方案"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "v13_plans.sqlite3"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.execute(
        """CREATE TABLE IF NOT EXISTS cost_plans (
            id TEXT PRIMARY KEY,
            scope TEXT NOT NULL,
            summary TEXT NOT NULL,
            snapshot BLOB NOT NULL
        )"""
    )
    return conn


def list_plans(scope: str) -> list[dict]:
    with closing(_connect()) as conn:
        return [
            json.loads(r[0])
            for r in conn.execute(
                "SELECT summary FROM cost_plans WHERE scope=? ORDER BY rowid DESC", (scope,)
            )
        ]


def save_plan(scope: str, name: str, payload: dict, result: dict) -> dict:
    plan_id = uuid4().hex
    meta = result["meta"]
    fused = result["fused"]
    fca = result["fca"]
    summary = {
        "id": plan_id,
        "name": name.strip(),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "business": result["business"],
        "region": result["region"],
        "preset_title": result["preset_title"],
        "client": meta["client"],
        "project": meta["project"],
        "anchor_amount": round(result["topdown"]["anchor_amount"], 2) if result["topdown"] else None,
        "engineering_hours": result["bottomup"]["total_hours"],
        "total_cost": round(fused["total_cost"], 2),
        "price_ex_vat": round(fused["price_ex_vat"], 2),
        "price_inc_vat": round(fused["price_inc_vat"], 2),
        "margin": round(fused["margin"] * 100, 2),
        "fca_best": round(fca["b_price"], 2),
        "fca_bid": round(fca["c_price"], 2),
    }
    snapshot = {
        "payload": payload,
        "result": {k: v for k, v in result.items() if k != "_export"},
    }
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO cost_plans (id, scope, summary, snapshot) VALUES (?, ?, ?, ?)",
            (plan_id, scope, json.dumps(summary, ensure_ascii=False), gzip.compress(json.dumps(snapshot, ensure_ascii=False).encode("utf-8"))),
        )
    return summary


def get_plan(scope: str, plan_id: str) -> dict | None:
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT summary, snapshot FROM cost_plans WHERE scope=? AND id=?", (scope, plan_id)
        ).fetchone()
    if not row:
        return None
    snap = json.loads(gzip.decompress(row[1]).decode("utf-8"))
    return {"summary": json.loads(row[0]), **snap}


def delete_plan(scope: str, plan_id: str) -> bool:
    with closing(_connect()) as conn, conn:
        cur = conn.execute("DELETE FROM cost_plans WHERE scope=? AND id=?", (scope, plan_id))
        return cur.rowcount > 0


def compare_plans(scope: str, plan_id: str, baseline_id: str) -> dict | None:
    a = get_plan(scope, baseline_id)
    b = get_plan(scope, plan_id)
    if not a or not b:
        return None

    ra, rb = a["result"], b["result"]
    fa, fb = ra["fused"], rb["fused"]
    diffs = []

    def add(label: str, v1: float, v2: float, unit: str = "元"):
        if abs(v1 - v2) > 0.005:
            diffs.append({
                "label": label,
                "baseline": round(v1, 2),
                "current": round(v2, 2),
                "delta": round(v2 - v1, 2),
                "unit": unit,
            })

    if ra["topdown"] and rb["topdown"]:
        add("采购锚点金额", ra["topdown"]["anchor_amount"], rb["topdown"]["anchor_amount"])
    if ra.get("engineering") and rb.get("engineering"):
        add("产线复杂度系数", COMPLEXITY_FACTORS[ra["engineering"]["complexity"]],
            COMPLEXITY_FACTORS[rb["engineering"]["complexity"]], "倍")
        for key, label, unit in [
            ("robot_qty", "机器人", "台"), ("station_qty", "工位", "个"),
            ("fixture_qty", "夹具", "套"), ("plc_qty", "PLC", "台"),
            ("duration_months", "工期", "月"), ("shift_count", "每日班次", "班"),
            ("productivity_factor", "工时校准系数", "倍"),
        ]:
            add(label, ra["engineering"][key], rb["engineering"][key], unit)
        add("工程预测总工时", ra["bottomup"]["predicted_hours"], rb["bottomup"]["predicted_hours"], "h")
        add("采纳总工时", ra["bottomup"]["total_hours"], rb["bottomup"]["total_hours"], "h")
        add("工程核算成本", ra["bottomup"]["total_cost"], rb["bottomup"]["total_cost"])
    for row in V13_ROWS:
        k = row["key"]
        add(f"{k} · {row['cn']}", fa["amounts"][k], fb["amounts"][k])
    add("项目总成本 (D24)", fa["total_cost"], fb["total_cost"])
    add("目标毛利率", fa["margin"] * 100, fb["margin"] * 100, "%")
    add("项目未税报价 (D31)", fa["price_ex_vat"], fb["price_ex_vat"])
    add("项目含税报价 (E31)", fa["price_inc_vat"], fb["price_inc_vat"])
    add("FCA 预估未税价", ra["fca"]["b_price"], rb["fca"]["b_price"])
    add("FCA 投标未税价", ra["fca"]["c_price"], rb["fca"]["c_price"])

    return {
        "baseline": a["summary"],
        "current": b["summary"],
        "diffs": diffs,
    }
