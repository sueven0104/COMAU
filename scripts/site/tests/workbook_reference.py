"""Exercise the real local upload and download handlers with the verified demo only."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
from workbook_checks import change_locked_column, check_clean, edit, save, snapshot

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / "quotes"))
os.environ.update(QUOTEINTEL_WEB_MODE="demo", QUOTES_LOG_LEVEL="ERROR")
from app.web import server
from app.demo import rfq, rfq_match

bundle = server.DEMO
assert bundle and server.CFG["db_path_abs"] == bundle.database
server._CONN = bundle.connect()
assert server.get_conn().execute("PRAGMA query_only").fetchone()[0]
server.masking._new_coefficient = lambda: 0.86
presets = json.loads((root / "scripts/site/presets.json").read_text(encoding="utf-8"))
groups = rfq_match._eligible(server.get_conn())
choices = {g[0]["id"]: index for index, g in enumerate(groups)}


def inquiry():
    book = openpyxl.Workbook()
    book.active["A1"] = "封面"
    ws = book.create_sheet("Parts Inquiry")
    ws.append(["Product", "Description", "Qty", "Brand", "Category"])
    ws.append(["七轴滑台", None, 2, None, "7-Axis"])
    ws.append(["自动MIG焊机", "AW5 500A", 3, "Weldora", "Arc Welding"])
    ws.append(["绝对不存在测试机", None, 1])
    ws.append(["总计", None, "=SUM(C2:C4)"])
    return save(book)


def equipment():
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "设备表"
    ws.merge_cells("A1:H1")
    ws["A1"] = "装配设备清单"
    ws.append(["设备名称", "规格型号", "品牌", "数量", "单位", "单价", "合计", "利旧/新增"])
    for n, name in enumerate(["自动MIG焊机", "测试无匹配", "七轴滑台", "七轴滑台", "七轴滑台"], 3):
        ws.append([name, None, None, 2, "台" if n == 3 else "套", 200 if n == 6 else None,
                   f"=D{n}*F{n}", "利旧" if n == 7 else "新增"])
    ws["B3"], ws["C3"] = "AW5 500A", "Weldora"
    ws["F3"].font = openpyxl.styles.Font(bold=True, color="FF112233")
    ws["F3"].fill = openpyxl.styles.PatternFill("solid", fgColor="FFFFCC00")
    ws["F3"].number_format = "#,##0.00"
    ws.freeze_panes = "A3"
    ws.column_dimensions["F"].width = 23
    aux = book.create_sheet("附件")
    aux["A1"] = "保留原内容"
    aux.sheet_state = "hidden"
    return save(book)


def scaled():
    book = openpyxl.Workbook()
    ws = book.active
    ws.append(["含13% 税"])
    ws.append(["设备名称", "数量", "单位", "单价（万元）"])
    ws.append(["自动MIG焊机", 3, "台"])
    eur = book.create_sheet("EUR")
    eur.append(["Equipment", "Quantity", "Unit Price (EUR)"])
    eur.append(["七轴滑台", 1])
    return save(book)


def file(name, data):
    return server.UploadFile(filename=name, file=BytesIO(data))


def export(response, masked):
    headers = {k: v for k, v in response.headers.items()
               if k in ("content-type", "content-disposition") or k.startswith("x-fill-")}
    return dict(headers=headers, book=snapshot(response.body, local_masked=masked))


def comparable(upload):
    # Batch and revision IDs are deliberately unique in each process.
    out = {k: v for k, v in upload.items() if k != "batch_id"}
    if "form" in out:
        out["form"] = {k: v for k, v in out["form"].items() if k != "revision"}
    return out


def run(label, filename, data, *, sample="", digest="", masked=False, live=False,
        classify=False, partial=False, production=False):
    calls = []

    def model(system, user, **kwargs):
        if digest:
            requests = json.loads(user)["requests"]
            items = [{"line": req["line"], "choice": choices[presets[digest][req["line"] - 1]]}
                     for req in requests]
            if partial:
                items[0]["choice"] = None
            answer = dict(items=items)
        else:
            answer = {"items": [{"id": 1, "category": "Arc Welding"}]}
        if live or classify:
            calls.append(dict(op="rfq" if digest else "classify", system=system, user=user,
                              text=json.dumps(answer, ensure_ascii=False)))
        return answer

    server.get_query_llm = lambda: SimpleNamespace(chat_json=model) if digest or classify else None
    server.api_masking_toggle(server.MaskIn(enabled=masked))

    def upload():
        return server.api_inquiry_upload(file(filename, data))

    local = upload()
    batch = local["batch_id"]
    draft = server.api_inquiry_draft(batch)
    exports = {"draft": export(draft, masked)}
    if production:
        # Only exercise the production dispatch branch. Keep the same pinned read-only connection.
        with patch.object(server, "DEMO", None), patch.object(server, "MODE", "production"):
            second = upload()
            assert comparable(second) == comparable(local)
            assert export(server.api_inquiry_draft(second["batch_id"]), masked) == exports["draft"]
            if local.get("form", {}).get("equipment"):
                assert export(server.api_inquiry_filled(second["batch_id"]), masked) == export(
                    server.api_inquiry_filled(batch), masked)

    if digest:
        # Capture the actual price/reference edits sent to the local Node cost renderer.
        # Rendering cost sheets belongs to the JS tests, outside the Python file bridge.
        with patch.object(rfq, "runtime", return_value=("node", ".")), patch.object(
                rfq.subprocess, "run", return_value=SimpleNamespace(stdout=b"PK")) as writer:
            server.api_inquiry_filled(batch)
        edits = json.loads(writer.call_args.kwargs["input"])["edits"]
        assert len(edits) == local["count"] - int(partial)
        if not masked and not partial:
            assert [r["ref"] for r in local["results"]] == [f"Q-{n:04d}" for n in presets[digest]]
        missing = [[r["sheet"], r["target"]] for r in local["results"] if r["suggested_price"] is None]
        assert len(missing) == int(partial)
        exports["filled"] = {"edits": edits, "missing": missing}
    elif local.get("form", {}).get("equipment"):
        exports["filled"] = export(server.api_inquiry_filled(batch), masked)
        if label == "equipment":
            assert local["count"] == 3
            assert "_QuoteIntelSource" in exports["draft"]["book"]["names"]
            assert exports["filled"]["book"]["sheets"]["设备表"]["cells"]["F3"][0] == 47800
            invalid = file("设备表_核价草稿.xlsx", edit(draft.body, invalid=True))
            try:
                server.api_inquiry_fill_from_draft(batch, invalid)
            except server.HTTPException as exc:
                assert exc.status_code == 422 and "非负数字" in exc.detail
                exports["draft"]["invalid"] = exc.detail
            else:
                raise AssertionError("Negative price should fail before export")
            locked = {}
            for header, reason in (("数量", "草稿原表内容"), ("建议单价", "建议单价或报价行顺序")):
                changed = change_locked_column(draft.body, header)
                for active in (True, False):
                    invalid = file("设备表_核价草稿.xlsx", changed)
                    try:
                        if active:
                            server.api_inquiry_fill_from_draft(batch, invalid)
                        else:
                            server.api_standalone_fill_from_draft(invalid)
                    except server.HTTPException as exc:
                        assert exc.status_code == 422 and reason in exc.detail
                        assert locked.setdefault(header, exc.detail) == exc.detail
                    else:
                        raise AssertionError(f"Unexpected edit to {header} accepted")
            exports["draft"]["locked"] = locked
            edited = edit(draft.body)
            for name in ("refill", "standalone"):
                modified = file("设备表_核价草稿.xlsx", edited)
                response = (server.api_inquiry_fill_from_draft(batch, modified)
                            if name == "refill" else server.api_standalone_fill_from_draft(modified))
                check_clean(response.body)
                assert [response.headers["X-Fill-" + key] for key in
                        ["Total", "Filled", "Modified", "Added", "Cleared"]] == ["3", "2", "1", "1", "1"]
                exports[name] = export(response, masked)
    elif label == "ordinary":
        multi, exact, missing = local["results"]
        assert multi["suggested_price"] is None
        assert [p["currency"] for p in multi["currency_prices"]] == ["CNY", "EUR", "USD"]
        assert exact["suggested_price"] == 47800 and missing["tier"] == "无匹配"
        assert (exact["unit"], exact["tax_included"]) == ("台", 0) and exact["confidence_label"]
        assert "raw_data/" in json.dumps(exports["draft"]["book"])
    if classify:
        assert calls and local["results"][-1]["tier"] != "无匹配"
    if live:
        assert len(calls) == 1 and not local["form"]["failed"]
    return dict(label=label, data=base64.b64encode(data).decode(), sample=sample, calls=calls,
                payload=dict(filename=filename, masked=masked, live=live, allowCategory=classify),
                upload=comparable(local), exports=exports)


cases = [
    run("ordinary", "询价.xlsx", inquiry(), production=True),
    run("classify", "分类.xlsx", inquiry(), classify=True),
    run("equipment", "设备表.xlsx", equipment(), production=True),
    run("scale-tax-eur", "多表.xlsx", scaled(), production=True),
]
for number, name in enumerate(server.demo.INQUIRIES, 1):
    sample = f"inquiry-{number}"
    cases.append(run(sample, name, bundle.checked("inquiry/" + name).read_bytes(), sample=sample))
for number, (digest, name) in enumerate(rfq.FORMS.items(), 1):
    sample = f"forms-{number}"
    raw = rfq.original(digest)
    cases.append(run(sample, name, raw, sample=sample, digest=digest))
    if number == 3:
        for kind, partial in (("live", False), ("partial", True)):
            cases.append(run(kind, name, raw, sample=sample, digest=digest, live=True, partial=partial))
cases.append(run("masked-rfq", name, raw, sample=sample, digest=digest, masked=True))
cases.append(run("masked-equipment", "设备表.xlsx", equipment(), masked=True))
cases.append(run("masked-inquiry", "询价.xlsx", inquiry(), masked=True))
print(json.dumps(cases, ensure_ascii=False, allow_nan=False))
