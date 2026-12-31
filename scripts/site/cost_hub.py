"""Route browser operations to the local cost handlers appended at build time."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import quote
from zipfile import BadZipFile

from app import masking
from app.routes import HTTPException
from workbooks import BATCHES, FORM_META, INPUT, Response


def dispatch(payload):
    action = payload["operation"]
    body = payload.get("body")
    if action == "presets":
        return api_cost_presets()
    if action == "calculate":
        return api_cost_calculate(body)
    if action == "seed-bottomup":
        return api_cost_seed_bottomup(body)
    if action in ("parse-list", "from-batch"):
        rates = {k: float(v) for k, v in payload["rates"].items()
                 if k in ("eur_cny", "usd_cny", "vat_rate")}
        if action == "from-batch":
            return api_cost_from_batch(payload["batch_id"], **rates)
        name = Path(payload.get("filename") or "客户清单.xlsx").name
        upload = SimpleNamespace(file=BytesIO(INPUT.read_bytes()), filename=name)
        return api_cost_parse_list(upload, **rates)
    if action == "export-v13":
        return api_cost_export_v13(body)
    if action == "save":
        return api_cost_plans_save(body)
    if action == "compare":
        from .plans import compare_snapshots
        return compare_snapshots(body["baseline"], body["current"])
    raise ValueError("不支持的成本测算操作")
