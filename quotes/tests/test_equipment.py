from app.matching.equipment import Equipment
from app.matching import tesla
from collections import defaultdict


def test_equipment_sparse_rows_without_sheet_dimensions():
    """An exported sheet can omit its dimension and all trailing empty cells."""
    from io import BytesIO
    from openpyxl import Workbook
    from app.matching.equipment import parse

    book = Workbook(write_only=True)
    sheet = book.create_sheet("设备")
    sheet.append(["序号", "设备名称", "数量", "单价", "品牌"])
    sheet.append([1, "换枪盘", 2])
    sheet.append([])
    sheet.append(["备注"])
    sheet.append([2, "已有报价", 1, 90])
    data = BytesIO()
    book.save(data)
    rows = parse(data.getvalue())
    assert [(r.product, r.target, r.brand) for r in rows] == [("换枪盘", "D2", None)]


def test_tesla_scope_and_currency():
    line = Equipment(14,"Robot 7-axis",unit="each",detail="Manufacturing-Line Robot 7th Axis",
                     code="41.31.19.03")
    data = defaultdict(list)
    for n,(price,spec,currency,tax) in enumerate([
            (10,"4M","CNY",0),(20,"6M","CNY",0),(90,"8M","CNY",0),
            (100,"8M*2","CNY",0),(100,"8M","EUR",0),(100,"8M","CNY",1)]):
        name = "机器人七轴（含底座）"
        data[name].append(dict(id=n,product_name=name,spec=spec,unit_price=price,
                               unit="台",currency=currency,tax_included=tax))
    assert tesla.match(line,data).suggested_price == 20
    line.code = "41.31.19.01"
    assert tesla.match(line,data).suggested_price is None


def test_rip_hip_share_code():
    line = Equipment(15,"RIP",unit="each",detail="Data Communications Peripheral Data Equipment",
                     code="27.24.00.00")
    data = defaultdict(list)
    for name in ("HIP水加气","RIP气"):
        data[name.lower()].append(dict(id=1,product_name=name,unit_price=50,unit="套",
                                      currency="CNY",tax_included=0))
    assert tesla.match(line,data).tier == "弱匹配"
    assert tesla.match(line,data).suggested_price is None
    line.product = "HIP"
    assert tesla.match(line,data).suggested_price == 50


def test_semantic_hit_requires_same_code_and_uom():
    from app.matching import tesla_ai as ai
    line = Equipment(35,"Laser Scanner (9m)",unit="each",detail="Laser Scanner",code="41.36.19.08")
    review = dict(signature=ai.key(line),names=["scanner"],note="9m",mode="strong")
    ranked = [("scanner",0.7)]
    row = dict(uid="s:22",origin="sap",product_name="scanner",unit="NR",qty=3,
               unit_price=9000,tax_included=0,price_status="成交价",source_location="PO 1/2 行4")
    def check(rows):
        return ai.evaluate(line,review,ranked,{"scanner":rows})[0]
    result = check([row,dict(row,uid="s:23",source_location="PO 1/2 行6")])
    assert result.suggested_price == 9000 and not result.quote_item_ids
    assert "1 条" in result.basis
    for change in [dict(unit="M"),dict(tax_included=None),dict(tax_included=1),
                   dict(price_status="预估价"),dict(qty=0)]:
        assert check([dict(row,**change)]).suggested_price is None
    review["mode"]="weak"
    assert check([row]).suggested_price is None
    assert ai.evaluate(line,review,[],{"scanner":[row]})[0] is None
    line.code="41.36.19.09"
    assert check([row]) is None


def test_budget_only_for_reviewed_compatible_lines():
    from app.matching import tesla_ai as ai
    line = Equipment(12,"Robot",unit="each",detail="Manufacturing-Line Robots",code="41.31.19.00")
    name="机器人本体（标配）"
    review=dict(signature=ai.key(line),names=[name],note="型号待核",mode="weak")
    row=dict(uid="q:1",origin="quote",product_name=name,spec="基础型，工作半径 2.0-2.7 m",
             unit="台",unit_price=1130,tax_included=1,price_status="本次报价")
    def result(**changes):
        return ai.evaluate(line,review,[(name,0.72)],{name:[dict(row,**changes)]})[0]
    assert result().suggested_price==1000
    assert result().budget_label=="含税折算"
    assert result(tax_included=0).suggested_price==1130
    for bad in (dict(tax_included=None),dict(unit="kg"),dict(spec="特大型"),dict(price_status="预估价")):
        assert result(**bad).suggested_price is None
    line.code="41.31.19.01"
    assert result() is None


def test_seal_kits_sum_both_net_components():
    from app.matching import tesla_ai as ai
    line=Equipment(1,"System seal kits for pilot shop",unit="each")
    names=["供胶泵密封组套","胶枪密封组套"]
    review=dict(signature=ai.key(line),names=names,mode="weak",note="配置待核")
    pool={name:[dict(uid=f"q:{i}",origin="quote",product_name=name,unit="套",
                     unit_price=price,tax_included=1,price_status="本次报价")]
          for i,(name,price) in enumerate(zip(names,[3390,2260]))}
    def result():
        return ai.evaluate(line,review,[(name,0.8) for name in names],pool)[0]
    assert result().suggested_price==5000
    del pool[names[0]]
    assert result().suggested_price is None


def test_equipment_match_count_units_bidirectional_and_excludes_lot():
    from app import db
    from app.matching import equipment

    conn = db.connect(":memory:")
    fid = db.upsert_source_file(conn, {
        "path": "D:/a.xlsx", "content_hash": "h", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, fid, "BAIC", [
        {"supplier": "甲", "category": "Tool Changer", "product_name": "工具快换装置-工具侧",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 30000.0, "currency": "CNY", "tax_included": 0,
         "price_status": "成交价", "quote_date": "2026-09-01", "terms": None,
         "source_location": "R2", "confidence": 0.9, "needs_review": 0},
    ])
    lines = [
        Equipment(3, "换枪盘-工具侧", unit="套", currency="CNY", tax=0),
        Equipment(4, "换枪盘-工具侧", unit="个", currency="CNY", tax=0),
        Equipment(5, "换枪盘-工具侧", unit="批", currency="CNY", tax=0),
    ]
    res = equipment.match(conn, lines, use_review=False)
    assert res[0].suggested_price == 30000.0 and "单位兼容" not in res[0].explanation
    assert res[1].suggested_price == 30000.0 and "清单 个 vs 历史 套" in res[1].explanation
    assert res[2].suggested_price is None and res[2].tier == "无匹配"
