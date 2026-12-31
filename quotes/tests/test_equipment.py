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


def test_ba_summary_deal_price_priority_and_tesla_domain_rules():
    from app import db
    from app.matching import equipment, tesla_ai

    conn = db.connect(":memory:")
    ba_fid = db.upsert_source_file(conn, {
        "path": "raw_data/BA汇总/BA_summary_part001.xlsx", "content_hash": "h1", "file_type": ".xlsx",
        "project_code": "BA汇总", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    other_fid = db.upsert_source_file(conn, {
        "path": "raw_data/BAIC/quote.xlsx", "content_hash": "h2", "file_type": ".xlsx",
        "project_code": "BAIC", "email_subject": None, "email_from": None,
        "email_date": None, "email_body": None, "processed_at": db.now()})
    db.insert_quote_items(conn, ba_fid, "BA汇总", [
        {"supplier": "甲", "category": "Roller bed 滚床", "product_name": "升降滚床",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": None,
         "unit_price": 120000.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R2", "confidence": 1.0, "needs_review": 0},
        {"supplier": "乙", "category": "Roller bed 滚床", "product_name": "升降滚床",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": None,
         "unit_price": 280000.0, "currency": "CNY", "tax_included": 0,
         "price_status": "本次报价", "quote_date": "2026-02-01", "terms": None,
         "source_location": "R3", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Sealing 涂胶", "product_name": "自动涂胶系统",
         "spec": "200L", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 300000.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R4", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Sealing 涂胶", "product_name": "人工涂胶设备",
         "spec": "20L", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 108000.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R5", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Vision 视觉", "product_name": "3D涂胶检测系统",
         "spec": "一拖一", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 136000.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R6", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Fence", "product_name": "围栏",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "m",
         "unit_price": 665.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R7", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Fence", "product_name": "门",
         "spec": None, "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 1313.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R8", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Robot 机器人", "product_name": "裸机器人",
         "spec": "KR120R2700-2", "brand": None, "model": None, "qty": 1, "unit": "台",
         "unit_price": 100000.0, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R9", "confidence": 1.0, "needs_review": 0},
        {"supplier": "甲", "category": "Robot 机器人", "product_name": "裸机器人",
         "spec": "KR210 R2700-2 QUANTEC 系列", "brand": None, "model": None, "qty": 1, "unit": "台",
         "unit_price": 152948.66, "currency": "CNY", "tax_included": None,
         "price_status": "成交价", "quote_date": "2026-01-01", "terms": None,
         "source_location": "R10", "confidence": 1.0, "needs_review": 0},
    ])
    db.insert_quote_items(conn, other_fid, "BAIC", [
        {"supplier": "丙", "category": "Sealing 涂胶", "product_name": "自动涂胶系统",
         "spec": "55加仑", "brand": None, "model": None, "qty": 1, "unit": "套",
         "unit_price": 150000.0, "currency": "CNY", "tax_included": 0,
         "price_status": "本次报价", "quote_date": "2026-05-01", "terms": None,
         "source_location": "R2", "confidence": 1.0, "needs_review": 0},
    ])
    sap_fid = conn.execute(
        "INSERT INTO sap_po_files(path,file_name,content_hash,imported_at) VALUES('SAP/CD6.XLSX','CD6.XLSX','s',?) RETURNING id",
        (db.now(),),
    ).fetchone()[0]
    conn.executemany(
        """INSERT INTO sap_po_items(sap_file_id,row_no,purchase_order,po_item,material_desc,
           po_qty,order_unit,net_price,order_value,currency,category,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        [
            (sap_fid, 2, "PO1", "10", "按钮", 2, "NR", 100.0, 200.0, "CNY", "Control", db.now()),
            (sap_fid, 3, "PO2", "10", "双手按钮安全继电器", 1, "NR", 1805.0, 1805.0, "CNY", "Safety", db.now()),
            (sap_fid, 4, "PO3", "10", "101172760 Both Hands Button", 1, "NR", 6674.4, 6674.4, "CNY", "Safety", db.now()),
        ],
    )
    conn.commit()

    def mk(row, product, detail, unit="each"):
        return Equipment(row, product, unit=unit, sheet="CostBreakdown", general="xl/worksheets/sheet2.xml", detail=detail)

    lines = [
        mk(8, "Roller system_Bosch-TS2", "Power Driven Roller Conveyors (Pallets)", "case"),
        mk(18, "Sealing gun with pump+handheld sealing application_windshield", "Adhesive Dispensing Systems"),
        mk(20, "Strcucture for manual sealing device", "Adhesive Dispensing Systems"),
        mk(21, "3D vision for sealing check", "Laser Measurement and Testing Equipment"),
        mk(24, "Vision check for glass decking_windshield", "Laser Measurement and Testing Equipment"),
        mk(27, "Fence", "Fences and Gates"),
        mk(28, "Safety fence door", "Fences and Gates"),
        mk(29, "Push button", "Switches and Push Buttons"),
        mk(12, "Robot", "Manufacturing-Line Robots"),
    ]
    res = tesla_ai.reviewed_matches(conn, lines)
    assert res["CostBreakdown", 8].suggested_price == 120000.0 and "BA汇总" in res["CostBreakdown", 8].basis
    assert res["CostBreakdown", 12].suggested_price == 152948.66 and "裸机器人" in res["CostBreakdown", 12].basis
    assert res["CostBreakdown", 18].suggested_price == 300000.0 and "BA汇总" in res["CostBreakdown", 18].basis
    assert res["CostBreakdown", 20].suggested_price == 108000.0 and "BA汇总" in res["CostBreakdown", 20].basis
    assert res["CostBreakdown", 21].suggested_price == 136000.0
    assert res["CostBreakdown", 24].suggested_price == res["CostBreakdown", 21].suggested_price
    # 围栏只有米价时，each 缺少长度，禁止自动填成一米的价格。
    assert res["CostBreakdown", 27].suggested_price is None
    assert "长度" in res["CostBreakdown", 27].explanation
    by_meter = tesla_ai.reviewed_matches(conn, [mk(27, "Fence", "Fences and Gates", "meter")])
    assert by_meter["CostBreakdown", 27].suggested_price == 665.0
    assert res["CostBreakdown", 28].suggested_price == 1313.0
    assert res["CostBreakdown", 29].suggested_price == 6674.4 and "Both Hands Button" in res["CostBreakdown", 29].basis


def test_trimmed_mean_rules():
    from app.pricing import trimmed_mean
    assert trimmed_mean([100]) == 100
    assert trimmed_mean([100, 200]) == 150
    assert trimmed_mean([10, 50, 9999]) == 50
    # 4..9: drop 1 min + 1 max
    assert trimmed_mean([1, 100, 200, 9999]) == 150
    assert trimmed_mean([1, 10, 20, 30, 40, 50, 9999]) == 30
    # >=10: drop 15% from each end (n=14 -> k=2)
    vals = [1, 2] + [100] * 10 + [9998, 9999]
    assert trimmed_mean(vals) == 100
