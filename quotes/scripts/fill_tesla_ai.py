"""Recompute Berlin prices from the read-only live catalog using local Qwen3 and reviewed candidates."""
from collections import Counter
from contextlib import closing
from datetime import datetime
from html import escape
from itertools import chain
import json
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import openpyxl

from app.matching import equipment, tesla, tesla_ai as ai


def verify(src, dest, lines, results):
    with ZipFile(src) as old, ZipFile(dest) as new:
        assert old.namelist()==new.namelist() and not new.testzip()
        for part in old.namelist():
            if part in (lines[0].part,lines[0].general):
                def cells(z):
                    return [(c.get("r"),[(x.attrib,x.text) for x in c.findall("{*}f")])
                            for c in ET.fromstring(z.read(part)).findall(".//{*}c") if c.find("{*}f") is not None]
                assert cells(old)==cells(new)
            elif part!="xl/styles.xml":
                assert old.read(part)==new.read(part),part
    with closing(openpyxl.load_workbook(dest,read_only=True)) as wb:
        assert wb["GeneralInfo"]["D24"].value=="CNY"
        rows=list(wb["CostBreakdown"].rows)
        for l,m in zip(lines,results,strict=True):
            row=rows[l.row_index-1]
            assert row[10].value==m.suggested_price
            level=tesla.grade(l,m)
            assert row[10].fill.fgColor.rgb==tesla.GREENS[level]
            assert row[38].value.startswith(tesla.grade_text(level))
            if m.suggested_price is not None:
                assert row[10].number_format=='#,##0.00' and m.currency=='CNY'


def fmt(n):
    return f"{n:,.2f}" if n is not None else "—"


def stats(results):
    return sum(m.tier!="无匹配" for m in results),sum(m.suggested_price is not None for m in results)


def summary(name,old,new):
    n=len(new)
    counts=Counter(m.budget_label or m.tier for m in new)
    a,b=stats(old)
    e,f=stats(new)
    print(name,n,(a,b),(e,f),counts)
    def field(x):
        return f"<td>{x} · {x/n:.1%}</td>"
    return (f"<tr><td>{name}</td><td>{n}</td>"+field(a)+field(e)+field(b)+field(f)+
            f"<td>+{(f-b)/n*100:.1f} 个百分点</td>"+
            "".join(f"<td>{counts[t]}</td>" for t in ("精确匹配","相似匹配","含税折算","近似规格","弱匹配","无匹配"))+"</tr>")


def entry(name,line,m,old,rows,ranking):
    note = m.explanation or ""
    if not rows:
        note="未找到范围相符的历史设备，跳过"
    tier=tesla.grade_text(tesla.grade(line,m))
    used=[]
    for r in rows:
        tax={0:"未税",1:"含税"}.get(r["tax_included"],"税别未知")
        info=" · ".join(map(str,[r["uid"],r["product_name"],r["spec"] or "无型号",
                         r["unit"] or "单位未知",tax,r["price_status"],r["quote_date"] or "日期未知"]))
        if m.suggested_price is not None:
            info+=" · ¥"+fmt(r["unit_price"])
            if r["tax_included"]:
                info+=" ÷ 1.13 → ¥"+fmt(ai.net(r))
        used.append(escape(info))
    ranks=[j for j,(n,s) in enumerate(ranking,1) if n in {r["product_name"].strip() for r in rows}]
    source=""
    if used:
        source=(f"<details><summary>{len(rows)} 条记录 · 语义排名 {', '.join(map(str,ranks))}</summary>"+
                "<br>".join(used)+"</details>")
    return f"""<tr data-file="{name}" data-kind="{tier}"><td>{name}<br>{line.target}</td>
<td><b>{escape(line.product)}</b><br>{escape(line.detail)}<br>{escape(line.code)} · {escape(line.unit)}</td>
<td><span style="background:#{tesla.GREENS[tesla.grade(line,m)][2:]};color:{'white' if tier[0] in '123' else '#0b311f'}">{tier}</span></td><td class="money">{fmt(old.suggested_price)}</td><td class="money">{fmt(m.suggested_price)}</td>
<td>{escape(m.basis or '—')}<br>{escape(note)}{source}</td></tr>"""


def baseline_from_export(name,lines):
    from app.matching.matcher import MatchResult
    file=ai.ROOT / "outputs/Tesla_AI_20261223_155233" / f"Tesla_{name}_AI_CNY.xlsm"
    previous=[]
    with closing(openpyxl.load_workbook(file,read_only=True)) as wb:
        sheet=list(wb["CostBreakdown"].rows)
        for line in lines:
            row=sheet[line.row_index-1]
            assert row[5].value.strip()==line.product
            amount=row[10].value
            label=(row[38].value or "").split(" · ")[0]
            tier={"强匹配":"精确匹配","参考价":"相似匹配","弱匹配":"弱匹配","":"无匹配"}[label]
            previous.append(MatchResult(line.row_index,tier,amount))
    return previous


def main():
    jobs=ai.templates()
    folder=ai.ROOT/"outputs"/datetime.now().strftime("Tesla_AI_%Y%m%d_%H%M%S")
    folder.mkdir()
    with closing(ai.connect()) as conn:
        pool=ai.catalog(conn)
        ranked=ai.retrieve(list(chain.from_iterable(jobs.values())),pool)
        cache=ai.CACHE/"retrieved.json"
        temp=cache.with_suffix(".tmp")
        temp.write_text(json.dumps(list(ranked.items()),ensure_ascii=False),encoding="utf8")
        temp.replace(cache)
        reviews=ai.decisions()
        report=[]
        body=[]
        combined=[[],[]]
        for f,lines in jobs.items():
            name="10K" if "10K" in f.name else "Pilot"
            baseline=baseline_from_export(name,lines)
            new=[]
            for line,old in zip(lines,baseline,strict=True):
                k=ai.key(line)
                m,rows=ai.evaluate(line,reviews.get(k),ranked[k],pool)
                if m is None:
                    from app.matching.matcher import MatchResult
                    m=MatchResult(line.row_index,"无匹配",explanation="无对应人民币未税报价")
                if old.suggested_price is not None:
                    assert old.suggested_price==m.suggested_price
                if m.budget_label:
                    assert old.tier=="弱匹配"
                if m.suggested_price is not None:
                    units={"each":("NR","台","套","set","sets"),"meter":("m","M")}[line.unit]
                    assert rows and all(r["tax_included"] in (0,1) and r["unit"] in units for r in rows)
                if line.product=="Manual lift assist":
                    print(name,line.target,line.qty,m.suggested_price)
                new.append(m)
                body.append(entry(name,line,m,old,rows,ranked[k]))
            live=equipment.match(conn,lines)
            assert [(m.tier,m.suggested_price,m.budget_label) for m in new]==[(m.tier,m.suggested_price,m.budget_label) for m in live]
            output=folder/f"Tesla_{name}_AI_CNY_green.xlsm"
            output.write_bytes(equipment.fill(f.read_bytes(),lines,new))
            verify(f,output,lines,new)
            report.append(summary(name,baseline,new))
            for target,src in zip(combined,[baseline,new]):
                target.extend(src)
        report.append(summary("合计",*combined))
    e,f=stats(combined[1])
    legend = "".join(f'<span style="display:inline-block;border-radius:5px;padding:6px 10px;margin:2px;color:{"white" if j<3 else "#0b311f"};background:#{rgb[2:]}">{tesla.grade_text(k)}</span>' for j,(k,rgb) in enumerate(tesla.GREENS.items()))
    html="""<!doctype html><html lang="zh"><meta charset="utf-8"><title>Tesla Berlin · 设备单价复核</title>
<style>body{margin:3vw;background:#f3f6fa;color:#19344c;font:15px/1.6 "Microsoft YaHei",sans-serif}h1{margin:0}small{color:#33736a;letter-spacing:2px}table{width:100%;border-collapse:collapse;background:white}
td,th{padding:10px 12px;text-align:left;vertical-align:top;border-bottom:1px solid #d9e4ee}th{background:#143753;color:white;position:sticky;top:0}
input,select{padding:10px 14px;margin:10px 8px 14px 0;border:1px solid #abc;border-radius:6px}input{width:32%}
td span{display:inline-block;white-space:nowrap;padding:3px 9px;border-radius:4px;background:#edf1f7}
.money{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}summary{cursor:pointer;color:#056762}details{font-size:13px}
tr:hover{background:#f7fafc}#detail td:nth-child(2){width:28%}#detail td:last-child{width:38%;overflow-wrap:anywhere}</style>
<small>TESLA BERLIN　 /　 COST BREAKDOWN</small><h1>设备单价复核 · 人民币未税</h1>
<p>统计范围为原表 Material 中数量大于零、K 列空白的明细行。与上一版 AI 工作簿逐行对比。绿色越深，取价依据越充分。1–5 级已填价，6–7 级留空。多条与单条按历史记录数区分，不代表独立供应商数量。</p>"""+legend+"""<p>按行计数，重复设备保留。</p>
<table><thead><tr><th>表</th><th>行数</th><th>原候选</th><th>新候选</th><th>原写价</th><th>新写价</th><th>写价率变化</th><th>强</th><th>原参考</th><th>含税折算</th><th>近似规格</th><th>弱</th><th>无</th></tr></thead><tbody>"""
    html+="".join(report)+f"""</tbody></table>
<p>本地 Qwen3 对 {len(ranked)} 组 F、G、H 与单位进行检索，比较 {len(pool):,} 个预筛后的历史名称，每组取前 60 个复核。排名表示语义接近程度。复核时额外检查用途、成套范围和规格。</p>
<p>仅对明确标注含税的报价除以 1.13，原未税价直接使用，税别未知时不推算。取样本中位数，泵与枪的密封件按各一套合计。s: 表示 SAP 采购行，q: 表示报价记录。展开记录可查原价、折算和规格。</p>
<p><b>预算复核提示</b>　含税折算与匹配等级分开标注。优先确认提升装置载荷、涂胶系统手持附件及视觉系统 3D 功能。光幕高度和防护等级近似仅供估价，不能据此选型。空白项未计入金额。</p>
<select id="file"><option value="">两份报价单</option><option>10K</option><option>Pilot</option></select>
<select id="kind"><option value="">全部等级</option>"""+''.join(f"<option>{tesla.grade_text(k)}</option>" for k in tesla.GREENS)+"""</select>
<input id="q" placeholder="查设备、Cost Code、K 列行号或记录编号"><b id="n"></b>
<table id="detail"><thead><tr><th>位置</th><th>F / G / H · 单位</th><th>复核结果</th><th>原单价</th><th>新单价</th><th>取价依据与待核事项</th></tr></thead><tbody>"""
    html+="".join(body)+"""</tbody></table><script>
const get=id=>document.getElementById(id);
function filter(){let n=0;for(const r of document.querySelectorAll('#detail tbody tr')){
r.hidden=!!((get('file').value&&r.dataset.file!==get('file').value)||(get('kind').value&&r.dataset.kind!==get('kind').value)||!r.textContent.toLowerCase().includes(get('q').value.trim().toLowerCase()));
if(!r.hidden)n++}get('n').textContent=n+' 行'}document.addEventListener('input',filter);filter()
</script></html>"""
    (folder/"匹配复核.html").write_text(html,encoding="utf8")
    print(folder)


if __name__=="__main__":
    main()
