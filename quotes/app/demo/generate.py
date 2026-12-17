"""生成固定业务场景。无生产库连接、外部模板、网络请求或 AI 提取步骤。"""
from collections import defaultdict
from datetime import date, timedelta
from random import Random

from .. import contacts, db
from ..sap import importer
from . import DATABASE, INQUIRIES, VERSION, digest
from .catalog import COMPANIES, PRODUCTS, PROJECTS
from .sources import message, print_quote, sheet

QUOTE_COLS = {"Project": 16, "Supplier": 26, "Category": 29, "Product": 29, "Description": 36,
              "Brand": 16, "Qty": 9, "Unit": 9, "Unit price": 16, "Currency": 13,
              "税别": 12, "价格状态": 14, "报价日期": 16, "交货条款": 30}
INQUIRY_COLS = {"Product": 32, "Description": 44, "Brand": 17, "Qty": 10, "Category": 32}
PO_COLS = {"Purchase Order": 21, "PO Item": 12, "WBS Element": 22, "Material": 19,
           "Material Description": 32, "Manufacturer Name": 26, "Manufacturer Part No.": 38,
           "Vendor Name": 24, "PO Vendor": 14, "PO Date": 15, "PO Quantity": 16,
           "Order Unit": 14, "PO Net Price": 18, "PO Currency": 17, "PO Order Value": 21,
           "Purchasing Group": 21, "Plant": 11, "PO Delivery Date": 20, "Qty Delivered": 17,
           "Open Quantity": 18, "Release status": 17}
# 五组固定的询比价和对应净价，方便现场从原件复算。
AXIS = [(128000, 119000), (125000, 115000), (118000, 108000),
        (110000, 102000), (105000, 98000)]
STATUS = ("本次报价", "历史报价", "预估价", "成交价", "未标注")
BRANDS = ("Nivaro", "Velora", "Axentra", "Rivono", "Weldora", "Cirvex", "Fixaro",
          "Orvena", "Bondix", "Optaryo")


def directory(folder, conn):
    rows = []
    for i, company in enumerate(COMPANIES):
        family = i // 8
        products = [p.name for p in PRODUCTS if p.family == family]
        labels = products
        if family == 3:
            labels = [["铆接枪", "拉铆枪", "SPR", "铆接设备", "铆枪", "Rivet Gun", "铆钉枪", "铆接枪"][i % 8]]
        if family == 0:
            labels += ["七轴设备", "7-Axis"]
        if family == 9:
            labels += ["视觉系统", "Vision System"]
        if family == 8:
            labels += ["涂胶设备", "55加仑涂胶机", "5加仑涂胶机"]
        if family == 1:
            labels += ["滚床", "Roller bed"]
        # 同厂销售与售后，包含代理商、缺失、多个邮箱及历史离职记录。
        for role in range(1 if i % 8 == 7 else 2):
            email = f"sales{i+1:02d}@supplier{i+1:02d}.example" if not role else f"service{i+1:02d}@supplier{i+1:02d}.example"
            if i == 24 and not role:
                email += "; team@riveting.example"
            remark = "售后支持" if role else "项目报价"
            if (i, role) == (26, 1):
                remark = "已离职，请联系销售"
            if (i, role) == (27, 1):
                email = ""
            rows.append([f"模拟{'顾问' if role else '销售'}{i+1:02d}", email,
                         f"000-555-{i+1:02d}{role:02d}", company, "是" if i % 3 == 2 else "否",
                         BRANDS[family], "、".join(dict.fromkeys(labels)), remark])
    path = folder / "contacts" / "供应商通讯录-模拟.xlsx"
    sheet(path, "DB", dict(zip(contacts.FIELDS, (19, 62, 18, 24, 13, 16, 155, 30))), rows)
    contacts.load(conn, path, apply=True)


def inquiries(folder):
    def exact(p):
        return [p.name, p.spec, BRANDS[p.family], 2, p.category]

    examples = [exact(PRODUCTS[0]), exact(PRODUCTS[9]),
                ["涂胶设备", "SL55 55加仑 双泵", "新品牌", 4, "Sealing 涂胶"],
                ["定制搬运平台及无人牵引小车", "重载低温室外导航防爆模块 9500mm", None, 2, "AGV"],
                ["第三方安全认证", "海外现场验收", None, 1, "3rd Party Certification"]]
    groups = [examples + [exact(p) for p in PRODUCTS if p.family in (2, 4, 5)],
              [exact(p) for p in PRODUCTS if p.family in (3, 8)] + examples[2:3],
              [exact(p) for p in PRODUCTS if p.family in (0, 1, 6, 9)] + examples[2:]]
    for name, rows in zip(INQUIRIES, groups):
        sheet(folder / "inquiry" / name, "Inquiry", INQUIRY_COLS, rows)


def _quote(p, vendor, when, price, currency="CNY", status="本次报价", upgrade=False, tax=0):
    return dict(supplier=COMPANIES[vendor], category=p.category, product_name=p.name,
                spec=p.spec + (" 加强型" if upgrade else ""), brand=BRANDS[p.family],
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
        db.insert_quote_items(conn, key, project, items)


def _po(i, project, item, vendor, when, net):
    qty = item["qty"]
    return [f"D45{i+1:08d}", "00010", f"{project}-BIW-{1+i%8:02d}",
            "DM-" + item["model"], item["product_name"], item["brand"], item["spec"],
            item["supplier"], f"DV{vendor+1:04d}", when, qty, item["unit"], net,
            item["currency"], round(net * qty, 2), f"D{vendor//8:02d}", "D001",
            when + timedelta(days=32), qty, 0, "Released"]


def ledgers(folder, conn):
    rng = Random(260317)
    orders = defaultdict(list)
    for batch in range(100):
        anchor = batch < 5
        project = PROJECTS[0] if anchor else PROJECTS[1 + (batch-5) % (len(PROJECTS)-1)]
        year = 2022 + batch % 5
        when = date(year, 2 + batch % 8, 8 + batch % 16)
        items, rows, eligible = [], [], []
        # 97 份 50 行、3 份 49 行，另有 3 份单项函件。
        for j in range(50 - int(batch >= 97)):
            i = batch * 50 + j
            p = PRODUCTS[i % len(PRODUCTS)]
            if anchor and j == 0:
                vendor = (0, 0, 1, 2, 1)[batch]
                item = _quote(PRODUCTS[0], vendor, when, AXIS[batch][0], status="历史报价")
            else:
                if anchor and p.category == "7-Axis":
                    p = PRODUCTS[9]
                vendor = p.family * 8 + (i // len(PRODUCTS) + i) % 8
                status = rng.choices(STATUS, weights=(40, 26, 10, 21, 3))[0]
                if p.category == "3rd Party Certification":
                    status = "预估价"  # 没有可直接采用的正式报价
                upgrade = i % 4 == 2
                currency = ("EUR" if i % 13 == 0 else "USD" if i % 29 == 0 else "CNY")
                tax = 1 if i % 9 == 0 else None if i % 37 == 0 else 0
                price = round(p.price * (1 + (2026-year) * 0.035) * rng.uniform(.94, 1.08)
                              * (1.2 if upgrade else 1) * (1.13 if tax else 1)
                              / {"CNY": 1, "EUR": 8, "USD": 7}[currency], 2)
                if i % 223 == 0:
                    price, status = None, "未标注"
                item = _quote(p, vendor, when if i % 193 else None, price, currency, status, upgrade, tax)
                if status in ("历史报价", "本次报价") and tax == 0 and item["quote_date"]:
                    eligible.append((item, vendor))
            item.update(source_location=f"Quotation!R{j+2}", item_project=project)
            items.append(item)
            rows.append([project, item["supplier"], item["category"], item["product_name"], item["spec"],
                         item["brand"], item["qty"], item["unit"], item["unit_price"], item["currency"],
                         {0: "未税", 1: "含税", None: "待确认"}[item["tax_included"]], item["price_status"],
                         when if item["quote_date"] else None, item["terms"]])
        dest = folder / "raw_data" / project
        dest.mkdir(exist_ok=True)
        path = dest / f"{project}-{year}-模拟询比价-{batch+1:03d}.xlsx"
        sheet(path, "Quotation", QUOTE_COLS, rows, {"Unit price"})
        _add_file(conn, folder, path, project, items)
        for k in range(100):
            if anchor and k == 0:
                item, vendor, net = items[0], (0, 0, 1, 2, 1)[batch], AXIS[batch][1]
            else:
                item, vendor = eligible[k % len(eligible)]
                net = round(item["unit_price"] * rng.uniform(.87, .98), 2)
            orders[year].append(_po(batch*100+k, project, item, vendor,
                                    when + timedelta(days=7 + k//2), net))
    for year, rows in orders.items():
        path = folder / "SAP" / f"DEMO-PO-{year}.xlsx"
        sheet(path, "Orders", PO_COLS, rows, {"PO Net Price", "PO Order Value"})
        importer.import_file(conn, path)
        with conn:
            conn.execute("UPDATE sap_po_files SET path=? WHERE path=?",
                         (path.relative_to(folder).as_posix(), str(path.resolve())))


def letters(folder, conn):
    for suffix, cat in ((".msg", "Rivet"), (".pdf", "Roller bed 滚床"), (".png", "Sealing 涂胶")):
        p = next(p for p in PRODUCTS if p.category == cat)
        vendor = p.family * 8
        when = date(2026, 11, 18)
        item = _quote(p, vendor, when, p.price)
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
        with conn:
            conn.execute("INSERT INTO demo_identity VALUES (?)", (VERSION,))
            conn.executemany("INSERT INTO suppliers(name) VALUES (?)", [(c,) for c in COMPANIES])
        directory(folder, conn)
        inquiries(folder)
        ledgers(folder, conn)
        letters(folder, conn)
        for table, count in (("quote_items", 5000), ("sap_po_items", 10000), ("supplier_contacts", 150)):
            if conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] != count:
                raise ValueError(f"{table} 条目数异常")
        cats = {r[0] for r in conn.execute("SELECT DISTINCT category FROM quote_items")}
        if cats != {p.category for p in PRODUCTS} or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("合成数据品类或来源关系不完整")
        conn.execute("PRAGMA journal_mode=DELETE")
    finally:
        conn.close()
