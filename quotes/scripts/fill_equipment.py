"""只读正式库，生成设备清单副本和本地核对清单。运行 python -m scripts.fill_equipment。"""
from datetime import datetime
from html import escape
from pathlib import Path
import sqlite3
from zipfile import ZipFile

from app.matching import equipment


def main():
    root = Path(__file__).resolve().parents[2]
    folder = root / "raw_data/Fill/Template"
    output = root / "outputs" / ("设备回填_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    output.mkdir(parents=True)
    db = sqlite3.connect((root / "quotes/data/quotes.db").as_uri()+"?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    report = ["""<!doctype html><meta charset=utf-8><title>设备回填核对</title>
<style>body{font:15px system-ui;margin:3%;color:#17324a}table{border-collapse:collapse;width:100%}
td,th{padding:8px;text-align:left;border-bottom:1px solid #ddd}th{background:#17324a;color:white;position:sticky;top:0}
summary{padding:14px;background:#eaf4fa;margin:10px 0;cursor:pointer}b{color:#006657}</style>
<h1>设备单价核对 · 内部参考</h1>历史可比单价取中位数，排除预估价。金华含税万元，未税价加 13%。Berlin 按人民币未税，黄色参考、橙色弱匹配留空，详见 AM 列，Stellantis 新增 H 列按人民币未税。
候选仅供核实，未换汇。Q 编号对应正式库记录，候选列显示其中一笔原价。"""]
    seen = set()
    for path in sorted(folder.iterdir(),key=lambda f:f.suffix):
        if path.name.startswith("~$") or path.suffix.lower() not in (".xlsx",".xlsm"):
            continue
        data = path.read_bytes()
        if data in seen:
            report.append(f"<p>{escape(path.name)} 与已处理模板内容相同，跳过。</p>")
            continue
        seen.add(data)
        lines = equipment.parse(data)
        if not lines:
            report.append(f"<p>{escape(path.name)} 未定位设备明细单价列，跳过。</p>")
            continue
        matches = equipment.match(db,lines)
        count = sum(m.suggested_price is not None for m in matches)
        print(path.name,count,len(lines))
        if count:
            dest = output / (path.stem+"_参考回填"+equipment.extension(data))
            dest.write_bytes(equipment.fill(data,lines,matches))
            with ZipFile(dest) as z:
                assert z.testzip() is None
        report.append(f"<details><summary>{escape(path.name)} · 回填 {count} / {len(lines)}</summary>"
                      "<table><tr><th>工作表 / 格</th><th>设备</th><th>写入值</th><th>依据</th><th>历史记录示例</th></tr>")
        for line, m in zip(lines,matches):
            sample = ""
            if m.quote_item_ids:
                row = db.execute("SELECT * FROM quote_items WHERE id=?", (m.quote_item_ids[0],)).fetchone()
                tax = {0:"未税",1:"含税"}.get(row["tax_included"],"税别未知")
                sample = f'Q-{row["id"]} {row["product_name"]} {row["unit_price"]} {row["currency"] or "币种未知"} / {row["unit"] or "单位未知"} {tax}'
            price = round(m.suggested_price/line.scale,6) if m.suggested_price else "—"
            cells = [line.sheet+" "+line.target,' / '.join(filter(None,[line.product,line.detail,line.code])),price,' · '.join(filter(None,[m.tier,m.basis,m.explanation])),sample]
            report.append("<tr>"+"".join(f"<td>{escape(str(v))}</td>" for v in cells)+"</tr>")
        report.append("</table></details>")
    db.close()
    (output/"回填核对.html").write_text("".join(report),encoding="utf8")
    print(output)


if __name__ == "__main__":
    main()
