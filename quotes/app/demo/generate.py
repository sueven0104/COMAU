"""生成固定业务场景。无生产库连接、外部模板、网络请求或 AI 提取步骤。"""
from datetime import date, timedelta
from random import Random

from .. import contacts, db
from ..sap import importer
from . import DATABASE, INQUIRIES, VERSION, digest
from .catalog import (COMPANIES, FREQUENT_PRODUCTS, INQUIRY_PRODUCTS, PRODUCTS, PROJECTS,
                      VENDORS_PER_FAMILY)
from .sources import message, print_quote, sheet

QUOTE_COLS = {"Project": 16, "Supplier": 26, "Category": 31, "Product": 46, "Description": 44,
              "Brand": 16, "Qty": 9, "Unit": 9, "Unit price": 16, "Currency": 13,
              "税别": 12, "价格状态": 14, "报价日期": 16, "交货条款": 30}
INQUIRY_COLS = {"Product": 46, "Description": 44, "Brand": 17, "Qty": 10, "Category": 32}
PO_COLS = {"Purchase Order": 21, "PO Item": 12, "WBS Element": 22, "Material": 19,
           "Material Description": 46, "Manufacturer Name": 26, "Manufacturer Part No.": 44,
           "Vendor Name": 24, "PO Vendor": 14, "PO Date": 15, "PO Quantity": 16,
           "Order Unit": 14, "PO Net Price": 18, "PO Currency": 17, "PO Order Value": 21,
           "Purchasing Group": 21, "Plant": 11, "PO Delivery Date": 20, "Qty Delivered": 17,
           "Open Quantity": 18, "Release status": 17}
# 五组固定的询比价和对应净价，方便现场从原件复算。
AXIS = [(128000, 119000), (125000, 115000), (118000, 108000),
        (110000, 102000), (105000, 98000)]
BRANDS = ("Nivaro", "Velora", "Axentra", "Rivono", "Weldora", "Cirvex", "Fixaro",
          "Orvena", "Bondix", "Optaryo")
# 六组设备按年轮换项目。运动组从 FALCON 起排，AURORA 的七轴始终只保留年度比价样例。
GROUPS = ((2,), (0, 1), (3, 4), (5, 6), (7, 8), (9,))
FREQUENT = {"Robot 机器人", "7-Axis", "Tooling 工具刀具", "Tool Changer 换枪盘",
            "Sealing 涂胶", "Vision 视觉", "Welding Gun 焊枪", "APC Conveyor",
            "Hoist 吊具", "Dressing 管线包", "Roller bed 滚床", "Rivet"}
# 通讯录按主营设备列关键词，避免将同类目的维保服务、备件误作设备供货范围。
SPECIALTIES = (
    "七轴设备、7-Axis、七轴滑台、机器人七轴（含底座）、转台、吊具、NC定位器、直线导轨、滑块、拖链、减速电机",
    "滚床、Roller bed、升降滚床、动力滚床、APC输送线、Skid、EMS",
    "机器人本体、搬运机器人、点焊机器人、管线包、换枪盘、机器人底座",
    "气动拉铆枪、电动拉铆枪、SPR枪、FSPR、FDS自流钻系统",
    "电伺服焊枪、气伺服焊枪、修磨器、自动钢点焊机、自动MIG焊机",
    "安全光栅、围栏、快速卷帘门、PLC控制柜、RIP 水气、信号电缆",
    "夹紧缸、强力夹紧器、零点快换模块、车门抓手、八角管、碳纤维抓手组件",
    "机器人调试、设备安装、包装运输费、钢平台、弧焊房、除尘设备",
    "涂胶设备、55加仑涂胶机、5加仑涂胶机、自动涂胶系统、滚边头、拧紧工具、刀具",
    "视觉系统、Vision System、抓件视觉引导、涂胶检测系统、激光器、检具、三维扫描仪、传感器、接近开关、光电开关",
)


def product(model):
    return next(p for p in PRODUCTS if p.spec.split()[0] == model)


def directory(folder, conn):
    rows = []
    for i, company in enumerate(COMPANIES):
        family, local = divmod(i, VENDORS_PER_FAMILY)
        labels = SPECIALTIES[family]
        if family == 3:
            labels += "、" + ("铆接枪", "拉铆枪", "SPR", "铆接设备", "铆枪", "Rivet Gun")[local]
        # 同厂销售与售后，包含代理商、缺失、多个邮箱及历史离职记录。
        for role in range(1 if local == VENDORS_PER_FAMILY - 1 else 2):
            email = f"sales{i+1:02d}@supplier{i+1:02d}.example" if not role else f"service{i+1:02d}@supplier{i+1:02d}.example"
            if family == 3 and local == 0 and not role:
                email += "; team@riveting.example"
            remark = "售后支持" if role else "项目报价"
            if (family, local, role) == (3, 2, 1):
                remark = "已离职，请联系销售"
            if (family, local, role) == (3, 3, 1):
                email = ""
            rows.append([f"模拟{'顾问' if role else '销售'}{i+1:02d}", email,
                         f"000-555-{i+1:02d}{role:02d}", company, "是" if i % 3 == 2 else "否",
                         BRANDS[family], labels, remark])
    path = folder / "contacts" / "供应商通讯录-模拟.xlsx"
    sheet(path, "DB", dict(zip(contacts.FIELDS, (19, 62, 18, 24, 13, 16, 155, 30))), rows)
    contacts.load(conn, path, apply=True)


def inquiries(folder):
    def exact(p):
        return [p.name, p.spec, BRANDS[p.family], 2, p.category]

    drill = product("FD6")
    examples = [exact(product("AX6")), exact(product("PB4")),
                [drill.name, drill.spec, "新品牌", 4, drill.category],
                ["无人搬运车中央管控终端", "低温室外导航 防爆触摸屏 支持三十车混行", None, 2, "AGV"],
                ["第三方安全认证", "海外现场验收", None, 1, "3rd Party Certification"]]
    groups = [examples + [exact(p) for p in INQUIRY_PRODUCTS if p.family in (2, 4, 5)],
              [exact(p) for p in INQUIRY_PRODUCTS if p.family in (3, 8)] + examples[2:3],
              [exact(p) for p in INQUIRY_PRODUCTS if p.family in (0, 1, 6, 9)] + examples[2:]]
    for name, rows in zip(INQUIRIES, groups):
        sheet(folder / "inquiry" / name, "Inquiry", INQUIRY_COLS, rows)


def _quote(p, vendor, when, price, currency="CNY", status="本次报价", tax=0):
    return dict(supplier=COMPANIES[vendor], category=p.category, product_name=p.name,
                spec=p.spec, brand=BRANDS[p.family],
                model=p.spec.split()[0], qty=2 + vendor % 5, unit=p.unit, unit_price=price,
                currency=currency, tax_included=tax, price_status=status,
                quote_date=when.isoformat() if when else None, terms="送货到厂，质保12个月")


def _add_file(conn, folder, path, project, items, subject=None, sender=None, body=None):
    rel = path.relative_to(folder).as_posix()
    rec = dict(path=rel, content_hash=digest(path), file_type=path.suffix, project_code=project,
               email_subject=subject, email_from=sender, email_body=body,
               email_date=items[0]["quote_date"] if subject else None, processed_at=db.now())
    with conn:
        key = db.upsert_source_file(conn, rec)
        return db.insert_quote_items(conn, key, project, items)


def _po(i, project, item, vendor, when, net):
    qty = item["qty"]
    return [f"D45{i+1:08d}", "00010", f"{project}-BIW-{1+i%8:02d}",
            "DM-" + item["model"], item["product_name"], item["brand"], item["spec"],
            item["supplier"], f"DV{vendor+1:04d}", when, qty, item["unit"], net,
            item["currency"], round(net * qty, 2), f"D{vendor//VENDORS_PER_FAMILY:02d}", "D001",
            when + timedelta(days=32), qty, 0, "Released"]


def _keep_year(p, index, year):
    """保留清单用价、对应的采购和少量多币种、税别与异常样例。"""
    return (year == 2026 or (year == 2025 and index % 2 == 1)
            or (year == 2024 and (index % 7 == 0 or p.category == "FDS 自流钻"))
            or (year < 2024 and index < 20 and p.category in FREQUENT))


def _history(p, index, year, when, rng):
    vendor = p.family * VENDORS_PER_FAMILY + (index + year) % VENDORS_PER_FAMILY
    status = {2026: "成交价" if index % 2 else "本次报价", 2025: "本次报价"}.get(year, "历史报价")
    currency, tax = "CNY", 0
    if year == 2024 and (index % 7 == 0 or p.category == "FDS 自流钻"):
        currency = "EUR"
    elif year == 2023 and index % 4 == 0:
        currency = "USD"
    if year == 2022:
        tax = (0, 1, None)[index % 3]
        status = ("历史报价", "未标注", "预估价", "本次报价")[index % 4]
    if p.category == "3rd Party Certification":
        status = "预估价"  # 基础清单的无匹配样本
    factor = 1 if year == 2026 else (1 + (2026-year) * .035) * rng.uniform(.98, 1.08)
    price = round(p.price * factor * (1.13 if tax else 1)
                  / {"CNY": 1, "EUR": 8, "USD": 7}[currency], 2)
    if status == "未标注":
        price = None
    item = _quote(p, vendor, when, price, currency, status, tax)
    net = None
    if status in ("历史报价", "本次报价") and tax == 0:
        net = round(price * rng.uniform(.87, .98), 2)
    return item, vendor, net


def _frequent_entries():
    """按设备组分配到已有项目，各规格只模拟一次询价和采购。"""
    rng = Random(260926)
    batches = {}
    for i, p in enumerate(FREQUENT_PRODUCTS):
        offset = rng.randrange(len(AXIS))
        group = next(j for j, families in enumerate(GROUPS) if p.family in families)
        project = (group + offset) % len(PROJECTS)
        vendor = p.family * VENDORS_PER_FAMILY + rng.randrange(VENDORS_PER_FAMILY)
        price = round(p.price * rng.uniform(.78, 1.24), 2)
        net = round(price * rng.uniform(.86, .97), 2)
        batches.setdefault((offset, project), []).append((i, p, vendor, price, net))
    return batches


def _write_orders(folder, conn, year, orders, quote_ids):
    path = folder / "SAP" / f"DEMO-PO-{year}.xlsx"
    sheet(path, "Orders", PO_COLS, orders, {"PO Net Price", "PO Order Value"})
    importer.import_file(conn, path)
    with conn:
        rel = path.relative_to(folder).as_posix()
        conn.execute("UPDATE sap_po_files SET path=? WHERE path=?", (rel, str(path.resolve())))
        # 以生成时的来源编号配对，避免把同名不同规格的采购挂到另一条报价上。
        conn.executemany("""
            INSERT INTO demo_sap_quotes(sap_id,quote_id)
            SELECT id,? FROM sap_po_items WHERE purchase_order=?
        """, [(qid, row[0]) for row, qid in zip(orders, quote_ids, strict=True)])
        conn.execute("""
            UPDATE sap_po_items SET category=q.category
            FROM demo_sap_quotes link JOIN quote_items q ON q.id=link.quote_id
            WHERE sap_po_items.id=link.sap_id
        """)


def ledgers(folder, conn):
    rng = Random(260317)
    batches = _frequent_entries()
    order_id = 0
    for offset, (ask, deal) in enumerate(AXIS):
        year = 2022 + offset
        orders, quote_ids = [], []
        for project_index, project in enumerate(PROJECTS):
            when = date(year, 2 + project_index, 8 + offset)
            entries = []
            if project == "AURORA":
                vendor = (0, 0, 1, 2, 1)[offset]
                anchor = _quote(product("AX6"), vendor, when, ask, status="历史报价")
                entries.append((anchor, vendor, deal))
            families = GROUPS[(project_index - offset) % len(GROUPS)]
            for index, p in enumerate(PRODUCTS):
                if p.family in families and _keep_year(p, index, year):
                    entries.append(_history(p, index, year, when, rng))
            for i, p, vendor, price, net in batches.get((offset, project_index), ()):
                item = _quote(p, vendor, when, price)
                # 独立的模拟品牌与料号，技术规格保存在 spec 中。
                item.update(brand=BRANDS[p.family] + " Pro", model=f"HF{i+1:04d}")
                entries.append((item, vendor, net))
            if not entries:
                continue
            items, rows = [], []
            for n, (item, vendor, net) in enumerate(entries, 2):
                item.update(source_location=f"Quotation!R{n}", item_project=project)
                items.append(item)
                rows.append([project, item["supplier"], item["category"], item["product_name"], item["spec"],
                             item["brand"], item["qty"], item["unit"], item["unit_price"], item["currency"],
                             {0: "未税", 1: "含税", None: "待确认"}[item["tax_included"]], item["price_status"],
                             when, item["terms"]])
                if net is not None:
                    orders.append(_po(order_id, project, item, vendor, when + timedelta(days=7), net))
                    order_id += 1
            dest = folder / "raw_data" / project
            dest.mkdir(exist_ok=True)
            path = dest / f"{project}-{year}-模拟询比价.xlsx"
            sheet(path, "Quotation", QUOTE_COLS, rows, {"Unit price"})
            ids = _add_file(conn, folder, path, project, items)
            quote_ids.extend(qid for qid, (_, _, net) in zip(ids, entries, strict=True) if net is not None)
        _write_orders(folder, conn, year, orders, quote_ids)


def letters(folder, conn):
    for suffix, cat in ((".msg", "Rivet"), (".pdf", "Roller bed 滚床"), (".png", "Sealing 涂胶")):
        p = next(p for p in PRODUCTS if p.category == cat)
        vendor = p.family * VENDORS_PER_FAMILY
        when = date(2026, 11, 18)
        item = _quote(p, vendor, when, p.price)
        item["item_project"] = "FALCON"
        subject = "模拟报价函 " + p.name
        path = folder / "raw_data" / "FALCON" / (subject + suffix)
        lines = [f"项目  FALCON     日期  {when}", "供方  " + item["supplier"],
                 f"设备  {p.name}    {p.spec}", f"数量  {item['qty']} {p.unit}",
                 f"未税单价  CNY {p.price:,.2f} / {p.unit}", item["terms"], "此数据仅供模拟演示"]
        if suffix == ".msg":
            sender = f"sales{vendor+1:02d}@supplier{vendor+1:02d}.example"
            body = "\r\n".join(lines)
            message(path, subject, sender, when, body)
            item["source_location"] = "邮件正文"
            _add_file(conn, folder, path, "FALCON", [item], subject, sender, body)
        else:
            print_quote(path, subject, lines)
            item["source_location"] = "第1页" if suffix == ".pdf" else "图片"
            _add_file(conn, folder, path, "FALCON", [item])


def populate(folder):
    for name in ("data", "raw_data", "SAP", "contacts", "inquiry"):
        (folder / name).mkdir()
    conn = db.connect(folder / DATABASE)
    try:
        conn.execute("CREATE TABLE demo_identity(version TEXT NOT NULL)")
        conn.execute("""CREATE TABLE demo_sap_quotes(
            sap_id INTEGER PRIMARY KEY REFERENCES sap_po_items(id),
            quote_id INTEGER NOT NULL UNIQUE REFERENCES quote_items(id))""")
        with conn:
            conn.execute("INSERT INTO demo_identity VALUES (?)", (VERSION,))
            conn.executemany("INSERT INTO suppliers(name) VALUES (?)", [(c,) for c in COMPANIES])
        directory(folder, conn)
        inquiries(folder)
        ledgers(folder, conn)
        letters(folder, conn)
        # 防止精简时遗漏主机厂空表的可用价格，或让 SAP 的品类与报价脱节。
        quotes = set(map(tuple, conn.execute(
            "SELECT category,product_name,spec FROM quote_items WHERE price_status IN ('本次报价','成交价') "
            "AND unit_price>0 AND currency='CNY' AND tax_included=0")))
        expected = {(p.category, p.name, p.spec) for p in PRODUCTS + FREQUENT_PRODUCTS
                    if p.category != "3rd Party Certification"}
        orders = set(map(tuple, conn.execute(
            "SELECT category,material_desc,manufacturer_part_no FROM sap_po_items")))
        counts = conn.execute("""SELECT (SELECT COUNT(*) FROM quote_items),
            (SELECT COUNT(*) FROM sap_po_items), (SELECT COUNT(*) FROM demo_sap_quotes)""").fetchone()
        if counts[0] + counts[1] > 2000:
            raise ValueError("模拟报价及 SAP 采购合计超过 2000 条")
        mismatch = conn.execute("""
            SELECT 1 FROM demo_sap_quotes l
            JOIN sap_po_items s ON s.id=l.sap_id JOIN quote_items q ON q.id=l.quote_id
            WHERE (s.category,s.material_desc,s.manufacturer_part_no,s.manufacturer)
               IS NOT (q.category,q.product_name,q.spec,q.brand) LIMIT 1
        """).fetchone()
        if (mismatch or counts[1] != counts[2] or quotes != expected or orders != expected
                or conn.execute("PRAGMA foreign_key_check").fetchone()):
            raise ValueError("模拟报价、采购明细或来源关系不完整")
        conn.execute("PRAGMA journal_mode=DELETE")
    finally:
        conn.close()
