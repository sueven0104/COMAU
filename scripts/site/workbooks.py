"""Transfer files between the browser worker and the local inquiry handlers.

sync_workbooks.py appends the selected server functions at build time. The
worker is single-threaded and owns its in-memory batches and temporary files.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from contextlib import closing
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import time
from types import SimpleNamespace
from urllib.parse import quote
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import openpyxl

from app import masking
from app.demo import rfq
from app.demo.presets import INQUIRIES, REPLAYS
from app.export import draft as draft_mod
from app.ingestion.llm_client import LLMError, parse_json_loose
from app.matching import equipment, inquiry as inquiry_mod, matcher as matcher_mod
from app.routes import get_conn, HTTPException, _RECENT_SCOPES

INPUT = Path("/tmp/upload.xlsx")
OUTPUT = Path("/tmp/output.xlsx")
logger = logging.getLogger(__name__)
# The drafts carry relative demo references, never a local file:// URL.
CFG = {"data_root_abs": None}
DEMO = SimpleNamespace(samples=INQUIRIES)
SAMPLES = {**INQUIRIES, **{key: f"forms-{n}" for n, key in enumerate(rfq.FORMS, 1)}}
_MASK_REVISION = uuid4().hex
_masked = masking.is_enabled()
_model = None


class Model:
    def __init__(self, sample, live):
        self.sample = sample
        self.live = live

    def chat_json(self, system, user, *, on_usage=None):
        op = "classify"
        if self.sample in REPLAYS:
            op = "rfq"
            replay = REPLAYS[self.sample]
            if hashlib.sha256(user.encode()).hexdigest() != replay["digest"]:
                raise ValueError("模拟候选已变化，请同步清单模板")
            if not self.live:
                return {"items": replay["items"]}
        import js
        value = parse_json_loose(js.modelCall(op, system, user))
        if on_usage and isinstance(value, dict) and type(value.get("tokens")) is int:
            on_usage(SimpleNamespace(total_tokens=value["tokens"]))
        return value


def get_query_llm():
    return _model


def Response(content, *, media_type, headers):
    OUTPUT.write_bytes(content)
    return {"headers": {"Content-Type": media_type, **headers}}


def _form_output(batch_id):
    """Apply the local RFQ edits to the original. Cost sheets use the JS template."""
    batch = BATCHES.get(batch_id)
    if not batch or not batch[2]:
        raise ValueError("本批次没有可回填的模拟空表，请重新上传")
    lines, matches, key = batch
    raw = FORM_META[batch_id]["original"]
    edits = rfq.price_edits(lines, masking.mask_matches(matches), masking.is_enabled())
    changes = defaultdict(dict)
    with closing(openpyxl.load_workbook(BytesIO(raw), read_only=True)) as wb:
        for sheet, price_cell, amount, ref_cell, ref in edits:
            part = wb[sheet]._worksheet_path.lstrip("/")
            changes[part].update({price_cell: amount, ref_cell: ref})
    out = BytesIO()
    with ZipFile(BytesIO(raw)) as src, ZipFile(out, "w") as dest:
        for info in src.infolist():
            xml = src.read(info)
            if info.filename in changes:
                xml = equipment.patch(xml, changes[info.filename])
            dest.writestr(info, xml)
    name = rfq.FORMS[key].replace("空表", "已回填").replace("Blank", "Filled")
    return _spreadsheet(out.getvalue(), name)


def _upload(file, payload):
    global _model
    raw = file.file.getvalue()
    sample = SAMPLES.get(hashlib.sha256(raw).hexdigest(), "")
    live = payload.get("live") is True
    classify = payload.get("allowCategory") is True and not masking.is_enabled()
    _model = Model(sample, live) if sample in REPLAYS or classify else None
    try:
        result = api_inquiry_upload(file)
    finally:
        _model = None
    result["sample"] = sample
    if sample in REPLAYS:
        result["form"]["live"] = live
        FORM_META[result["batch_id"]]["original"] = raw
    return result


def _handle(action, payload):
    """Return local upload JSON, or a header map for the bytes at OUTPUT."""
    global _MASK_REVISION, _masked
    masked = payload.get("masked", False) is True
    if masked != masking.is_enabled():
        masking.set_enabled(masked)
        _RECENT_SCOPES.clear()
    if masked != _masked:
        _masked = masked
        _MASK_REVISION = uuid4().hex
        BATCHES.clear()
        FORM_META.clear()

    batch = payload.get("batch_id")
    if action == "cost":
        from app.cost.site import dispatch
        result = dispatch(payload)
    elif action == "compare":
        common = dict(base=payload["base"], matches=[])
        result = compare_snapshots(dict(common, settings=payload["first"]),
                                   dict(common, settings=payload["second"]))
    elif action in ("upload", "refill"):
        name = Path(payload.get("filename") or "询价单.xlsx").name
        file = SimpleNamespace(file=BytesIO(INPUT.read_bytes()), filename=name)
        if action == "upload":
            result = _upload(file, payload)
        elif batch:
            result = api_inquiry_fill_from_draft(batch, file)
        else:
            result = api_standalone_fill_from_draft(file)
    elif action == "draft":
        result = api_inquiry_draft(batch)
    elif action == "filled":
        result = api_inquiry_filled(batch)
    else:
        raise ValueError("不支持的清单操作")
    return json.dumps(result, ensure_ascii=False, allow_nan=False)


def handle(action, payload_json):
    payload = json.loads(payload_json)
    batch = payload.get("batch_id")
    form = (hashlib.sha256(INPUT.read_bytes()).hexdigest() in rfq.FORMS
            if action == "upload" else bool(BATCHES.get(batch) and BATCHES[batch][2]))
    if not form or not payload.get("masked"):
        return _handle(action, payload)
    # Cost worksheets are rendered at build time with this same factor. Do
    # not change the coefficient for ordinary uploads or interactive queries.
    if not masking.is_enabled():
        masking.set_enabled(True)
        _RECENT_SCOPES.clear()
    previous = masking._coefficient
    try:
        from app.demo.presets import SAMPLE_FACTOR
        masking._coefficient = SAMPLE_FACTOR
        return _handle(action, payload)
    finally:
        masking._coefficient = previous
