"""Local semantic retrieval for Tesla material lines. No cloud calls or writes to the source DB."""
from collections import defaultdict
from pathlib import Path
from .matcher import MatchResult
import json
import re
import sqlite3
import urllib.request
import hashlib

from ..db import ALL_ITEMS_SQL
from ..pricing import (comparable, confidence, is_ba_summary, prefer_ba_deal,
                       reference_price, unit_compatible, unit_key)

MODEL = "text-embedding-qwen3-embedding-0.6b"
ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "outputs" / "tesla_local_vectors"
# Broad bilingual recall terms. Include every eligible supplier quote alongside PO materials.
TOPICS = re.compile(r"机器人|机座|底座|底板|七轴|第七|滑轨|地轨|助力|起重|吊|提升|升降|手动|葫芦|滚床|辊道|输送|移载|辊筒|机械手|平衡器|钢构|夹具|工装|抓手|料架|托盘|玻璃|围栏|护栏|防护网|安全门|门锁|门开关|门控|门限|门闩|指示灯|信号灯|三色|灯具|警灯|警示灯|灯柱|塔灯|多层灯|照明|灯管|急停|紧停|按钮|双手|both.?hands|two.?hand|触摸|触控|操作屏|显示屏|操作面板|操作界面|操作台|人机|控制柜|配电|电控柜|供电|电源|开关柜|光幕|光栅|扫描|视觉|相机|检测系统|摄像|激光|交换机|网络模块|以太网|集线器|通信模块|通讯模块|总线模块|输入模块|输出模块|输入输出|安全模块|安全开关|感应开关|接近开关|光电开关|安全触点|接地线|地线|网线|动力线|信号线|传感器线|电力电缆|电源电缆|动力电缆|控制电缆|传感器电缆|网络电缆|线槽|桥架|电缆槽|母线|插座|连接器|接插件|管线包|喷嘴|出胶|胶嘴|胶枪|涂胶|打胶|胶泵|密封胶|密封包|胶阀|胶机|胶管|胶系统|胶站|胶检测|robot|riser|gripper|lift|hoist|fence|gantry|conveyor|fixture|pallet|tower|light|lamp|led |switch|scan|curtain|push.?button|stop|hmi|panel|cabinet|plc|io.?link|i/o|\bio\b|\bip67\b|profinet|ethernet|power supply|psu|cable tray|rip\b|hip\b|dressing|seal|nozzle|vision|dispen|adhesive|glue|camera|laser|connector|socket|plug|finger|swipe|safety|power cable|power distribution|digital module|安全.*模块|指示塔灯|触摸按钮|电控箱|接地电缆|hook|balancer|manipulator|悬臂吊|起升|低压电缆|高压电缆|feed cable|夹紧装置|吸盘|vacuum.*grip|线缆安装|抱具|真空吊|装配夹具|举升|封胶|施胶|玻璃涂|供胶|齿轮泵|胶桶|泵站|配电盘|控制屏|电气柜|送电电缆|machine vision|照相机|工业相机|三维检测|视觉检测|摄像头|刷卡|急停开关|配电箱|电气箱|电气辅材",re.I)


def catalog(conn):
    groups = defaultdict(list)
    sql = f"""SELECT uid,origin,project_code,product_name,unit,unit_price,qty,tax_included,category,price_status,quote_date,spec,source_location,source_path
              FROM ({ALL_ITEMS_SQL}) WHERE currency='CNY' AND unit_price>0"""
    for rec in conn.execute(sql):
        row = dict(rec)
        name = (row["product_name"] or "").strip()
        if not name or not comparable(row):
            continue
        if row["origin"]=="sap" and not TOPICS.search(name):
            continue
        groups[name].append(row)
    return groups


def embeddings(texts):
    import numpy as np
    CACHE.mkdir(parents=True,exist_ok=True)
    db = sqlite3.connect(CACHE / "qwen3.sqlite")
    try:
        keys = {t:hashlib.sha256((MODEL+t).encode()).digest() for t in dict.fromkeys(texts)}
        db.execute("CREATE TABLE IF NOT EXISTS vec (k BLOB PRIMARY KEY, v BLOB)")
        have = dict(db.execute("SELECT k,v FROM vec"))
        missing = [t for t,k in keys.items() if k not in have]
        for i in range(0,len(missing),48):
            batch = missing[i:i+48]
            req = urllib.request.Request("http://127.0.0.1:1234/v1/embeddings",
                    json.dumps(dict(input=batch,model=MODEL)).encode(),{"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=120) as response:
                result = json.load(response)
            items = sorted(result["data"],key=lambda x:x["index"])
            if [x["index"] for x in items]!=list(range(len(batch))):
                raise ValueError("Incomplete embeddings")
            with db:
                for t,item in zip(batch,items):
                    v = np.array(item["embedding"],dtype="float32")
                    if v.shape!=(1024,) or not np.isfinite(v).all() or not np.linalg.norm(v):
                        raise ValueError("Invalid embedding")
                    have[keys[t]] = (v/np.linalg.norm(v)).tobytes()
                    db.execute("INSERT OR REPLACE INTO vec VALUES (?,?)",(keys[t],have[keys[t]]))
            if i%480==0:
                print("Qwen3",i+len(batch),"/",len(missing),flush=True)
        return np.stack([np.frombuffer(have[keys[t]],dtype="float32") for t in texts])
    finally:
        db.close()


def connect():
    conn = sqlite3.connect((ROOT/"quotes/data/quotes.db").as_uri()+"?mode=ro",uri=True)
    conn.row_factory = sqlite3.Row
    return conn

# Query expansions for ambiguous engineering abbreviations and spelling variants.
EXPAND = {
    "E-stop":"emergency stop 急停按钮 急停开关",
    "Finger Swipe":"Fingerswipe touch switch 非接触按钮",
    "Push button":"按钮 pushbutton", "Pilot Light":"指示灯", "Tower Light":"塔灯",
    "Gate Switch":"安全门开关 door safety switch", "Robot":"工业机器人 robot arm",
    "Robot base":"机器人底座",
    "Robot 7-axis":"机器人七轴", "HMI":"HMI Panel 人机界面",
    "Low level LED lighting":"LED 照明灯", "PSU":"Power Supply Unit 开关电源",
    "Manual lift assist":"手动助力吊 智能提升装置 助力提升装置 intelligent lifting device",
    "Light Courtain (1650 mm)":"Safety Light Curtain 安全光幕 1650mm",
    "Light Curtain (1650 mm)":"Safety Light Curtain 安全光幕 1650mm",
    "Laser Scanner (9m)":"safety scanner 9m 安全激光扫描仪",
    "IP67 Profinet Switch 16 Ports":"PROFINET工业以太网交换机16口",
    "IP67 Ethernet Switch 16 Ports":"16 port managed Ethernet switch 交换机",
    "I/0 Block-Standard":"standard PROFINET I/O module",
    "I/0 Block-Safety":"Safety I/O module 安全输入输出模块",
    "IO Link Block-standard":"IO-Link module IO hub 从站模块",
    "Handling dressing":"搬运管线包","Sealing dressing":"涂胶管线包",
    "400VAC MPDP":"配电柜 main power distribution panel",
    "LVCP (PLC Panel)":"PLC control cabinet 控制柜",
    "Primary Feed Process Power Cable":"主供电动力电缆 power cable",
    "Cable Tray":"桥架 线槽", "Grounding Cable":"接地线", "Sensor Cable":"传感器电缆",
    "3D vision for sealing check":"3D涂胶检测系统 胶条质量检测",
    "Sealing gun with pump":"供胶泵 涂胶系统 供胶系统",
    "Sealing gun with pump+handheld sealing application":"涂胶枪 供胶泵 手动涂胶系统",
    "System seal kits":"涂胶系统密封组套 胶枪 供胶泵","Nozzles":"胶嘴 出胶嘴",
    "Safety fence door":"门 安全围栏门",
    "RIP":"RIP 水气单元","HIP":"HIP 水气单元","Fence":"安全围栏",
}


def key(line):
    return (line.product,line.detail,line.code,line.unit)


def retrieve(lines,groups):
    import numpy as np
    queries = list(dict.fromkeys(key(line) for line in lines))
    names = sorted(groups)
    context = [f"{f} | {g} | Cost Code {h} | {u}" for f,g,h,u in queries]
    terms = []
    for f,g,h,u in queries:
        tag = f.split("_")[0].split(" of ")[0].split(" for windshield")[0]
        if f.startswith("System seal kits"):
            tag = "System seal kits"
        terms.append(EXPAND.get(f,EXPAND.get(tag,f.replace("_"," "))))
    vectors = embeddings(names+context+terms)
    m = len(names)
    n = len(queries)
    scores = (0.48*vectors[m:m+n]+0.52*vectors[m+n:]) @ vectors[:m].T
    return {k:[(names[j],round(float(s[j]),5)) for j in np.argsort(-s)[:60]]
            for k,s in zip(queries,scores)}


def templates():
    from .equipment import parse
    files = sorted((ROOT/"raw_data/Fill/Template").glob("CostBreakdown_Berlin*equipment list.xlsm"))
    if len(files)!=2:
        raise ValueError("Expected the two original Berlin XLSM files")
    return {f:parse(f.read_bytes()) for f in files}


def decisions():
    return {tuple(r["signature"]):r for r in json.loads((CACHE/"review.json").read_text(encoding="utf8"))}


def _one_unit(rows, requested):
    """优先采用相同单位，兼容但口径不唯一时不自动估价。"""
    preferred = [r for r in rows if unit_key(r.get("unit")) == unit_key(requested)]
    if preferred:
        return preferred
    return rows if len({unit_key(r.get("unit")) for r in rows}) == 1 else []


def previous(line, review, ranked, groups):
    """A model hit alone never authorizes a price. Enforce reviewed scope and current unit/tax again."""
    signature = key(line)
    if not review or tuple(review["signature"]) != signature:
        return None, []
    hits = dict(ranked)
    names = [name for name in review["names"] if name in hits]
    if not names:
        return None, []
    rows = [r for name in names for r in groups.get(name,[])]
    if line.product=="Robot 7-axis":
        rows = [r for r in rows if re.fullmatch(r"(含七轴底座[,，])?\d+(\.\d+)?m",
                "".join((r["spec"] or "").lower().split()))]
    if line.product=="Safety fence door":
        rows = [r for r in rows if r["category"]=="Fence"]
    if not rows:
        return None, []
    units = {"each":{"NR","台","套","件","个"},"meter":{"M","m","米"}}.get(line.unit,set())
    eligible = []
    seen = set()
    for r in rows:
        if r["unit"] not in units or r["tax_included"]!=0 or r["price_status"] not in ("成交价","本次报价","历史报价"):
            continue
        if r["origin"]=="sap":
            if not r["qty"] or r["qty"]<=0:
                continue
            # Repeated WBS allocations of the same PO item count only once.
            source = (r["source_location"] or "").split(" 行")[0]
            if source and source not in ("PO /","PO ") and source in seen:
                continue
            seen.add(source)
        eligible.append(r)
    eligible = _one_unit(eligible, line.unit)
    price_ok = review["mode"] in ("ref","strong") and bool(eligible)
    used = prefer_ba_deal(eligible) if price_ok else rows
    basis = " / ".join(dict.fromkeys(r["product_name"].strip() for r in used))
    origins = "+".join(sorted({"SAP" if r["origin"]=="sap" else "报价" for r in used}))
    note = review["note"]
    tier = "弱匹配"
    amount = bounds = None
    if price_ok:
        tier = "精确匹配" if review["mode"]=="strong" else "相似匹配"
        prices = [r["unit_price"] for r in used]
        value, method = reference_price(used, prices)
        amount = round(value, 2) if value is not None else None
        if amount is None:
            tier, note = "弱匹配", method
        bounds = (min(prices),max(prices))
        basis += f" · {method}"
    elif review["mode"]!="weak":
        note = "当前无同单位人民币未税价"
    result = MatchResult(line.row_index,tier,amount,bounds,
                         [int(r["uid"][2:]) for r in used if r["origin"]=="quote"],
                         f"{origins} · {basis}", note, "CNY", tax_included=0, unit=line.unit,
                         confidence_label=confidence(used, amount, bounds, exact=tier == "精确匹配"))
    result.sample_count = len(used)
    return result, used


def _collect_domain(pool, predicate, *, requested_unit, allowed_units, allow_empty_unit=False):
    rows = []
    seen = set()
    for name, items in pool.items():
        for r in items:
            if r["price_status"] not in ("成交价", "本次报价", "历史报价"):
                continue
            if r["tax_included"] not in (0, 1):
                continue
            unit = (r.get("unit") or "").strip()
            if not ((unit in allowed_units and unit_compatible(requested_unit, unit))
                    or (allow_empty_unit and not unit)):
                continue
            if not predicate(name, r):
                continue
            if r["origin"] == "sap":
                po = (r["source_location"] or "").split(" 行")[0]
                if not r["qty"] or r["qty"] <= 0 or (po and po in seen):
                    continue
                seen.add(po)
            rows.append(r)
    if not rows:
        return []
    picked = prefer_ba_deal(_one_unit(rows, requested_unit))
    direct = [r for r in picked if r["tax_included"] == 0]
    return direct or picked


def _build_domain_result(line, used, note, *, budget_label="近似规格"):
    values = [net(r) for r in used]
    names = " / ".join(dict.fromkeys(r["product_name"].strip() for r in used))
    if any(is_ba_summary(r) for r in used):
        src = "BA汇总"
    elif all(r["origin"] == "sap" for r in used):
        src = "SAP"
    else:
        src = "+".join(sorted({"SAP" if r["origin"] == "sap" else "报价" for r in used}))
    tag = "含税折算" if any(r["tax_included"] for r in used) else budget_label
    if tag == "含税折算" and "含税" not in note:
        note = "含税÷1.13，" + note
    value, method = reference_price(used, values)
    bounds = min(values), max(values)
    basis = f"{src} · {names} · {method}"
    result = MatchResult(
        line.row_index, "相似匹配" if value is not None else "弱匹配",
        round(value, 2) if value is not None else None, bounds,
        [int(r["uid"][2:]) for r in used if r["origin"] == "quote"],
        basis, note if value is not None else method, "CNY",
        unit=line.unit, tax_included=0, confidence_label=confidence(used, value, bounds),
    )
    result.budget_label = tag
    result.sample_count = len(used)
    return result


def _domain_match(line, pool):
    """按工艺定义优先匹配（成交价优先，同档优先 BA 汇总）。"""
    p = (line.product or "").strip().lower()
    detail = (line.detail or "").strip()
    count_units = {"NR", "台", "套", "件", "个", "set", "sets"}

    def collect(predicate, **kwargs):
        return _collect_domain(pool, predicate, requested_unit=line.unit, **kwargs)

    if p == "robot":
        used = collect(
            lambda n, r: n == "裸机器人" and bool(re.search(r"(?<![0-9])210(?![0-9])", r.get("spec") or "")),
            allowed_units=count_units,
        )
        if used:
            return _build_domain_result(line, used, "按 BA汇总 210kg 负载裸机器人估算（成交价优先），臂展及型号待核")

    if p.startswith("roller system") or detail == "Power Driven Roller Conveyors (Pallets)":
        used = collect(
            lambda n, r: ("升降滚床" in n or "升降辊床" in n) and "改造" not in n and "打包" not in n,
            allowed_units=count_units | {"case"}, allow_empty_unit=line.unit == "case",
        )
        if used:
            return _build_domain_result(line, used, "按升降滚床估算（成交优先，同档优先 BA 汇总），规格及节距待核")

    if p.startswith("sealing gun with pump") and detail == "Adhesive Dispensing Systems":
        used = collect(lambda n, r: n == "自动涂胶系统", allowed_units=count_units)
        if not used:
            used = collect(
                lambda n, r: n == "55加仑自动涂胶系统（线状轨迹胶）" and ("单泵单枪" in (r.get("spec") or "") or not r.get("spec")),
                allowed_units=count_units,
            ) or collect(lambda n, r: n == "55加仑自动涂胶系统（线状轨迹胶）", allowed_units=count_units)
        if used:
            extra = "，手持附加装置未计" if "+handheld" in p else ""
            return _build_domain_result(line, used, "按自动涂胶系统估算（成交优先，同档优先 BA 汇总），泵型与加热配置待核" + extra)

    if "manual sealing" in p and detail == "Adhesive Dispensing Systems":
        used = collect(
            lambda n, r: n in ("手动涂胶系统", "手动涂胶设备", "人工涂胶设备", "55加仑手动涂胶系统", "5加仑手动涂胶系统"),
            allowed_units=count_units,
        )
        if used:
            return _build_domain_result(line, used, "按手动/人工涂胶设备估算（成交优先，同档优先 BA 汇总），容量及泵枪配置待核")

    if p == "3d vision for sealing check" or p.startswith("vision check"):
        used = collect(lambda n, r: n in ("3D涂胶检测系统", "涂胶检测系统"), allowed_units=count_units)
        if not used:
            used = collect(lambda n, r: n == "涂胶视觉检测设备", allowed_units=count_units)
        if used:
            return _build_domain_result(
                line, used,
                "按涂胶检测系统估算（3D vision 与 Vision check 同设备，成交优先，同档优先 BA 汇总），相机与测头配置待核",
            )

    if p == "fence":
        units = unit_key(line.unit)
        if units == "米":
            accepted = {"m", "M", "米", "meter", "meters"}
        elif units in {"个", "套", "台", "件"}:
            accepted = count_units | {"ea", "each", "pcs"}
        else:
            return MatchResult(line.row_index, "无匹配", explanation="请确认围栏长度和计价单位")
        used = collect(
            lambda n, r: r.get("category") == "Fence" and n == "围栏",
            allowed_units=accepted,
        )
        if used:
            unit_note = "围栏仅使用米价" if units == "米" else "围栏按件或套计价，需核对每件长度"
            return _build_domain_result(line, used, unit_note)
        return MatchResult(line.row_index, "弱匹配", currency="CNY", confidence_label="待核价",
                           explanation="没有相符的围栏计价单位，请确认每套长度后换算，未自动填价")

    if p == "safety fence door":
        used = collect(
            lambda n, r: r.get("category") == "Fence" and n in ("安全门", "门"),
            allowed_units=count_units,
        )
        if used:
            return _build_domain_result(line, used, "按安全门估算（成交优先，同档优先 BA 汇总），门体及锁具规格待核")

    if p == "push button":
        used = collect(
            lambda n, r: (
                ("双手按钮" in n or "both hands button" in n.lower()
                 or "two-hand" in n.lower() or "two hand" in n.lower())
                and "继电器" not in n and "relay" not in n.lower()
            ),
            allowed_units=count_units,
        )
        if used:
            note = ("按双手按钮估算（成交优先，同档优先 BA 汇总），型号待核" if any(is_ba_summary(r) for r in used)
                    else "BA汇总无双手按钮记录，参考 SAP 双手按钮（Both Hands Button）成交价，请核对型号")
            return _build_domain_result(line, used, note)
        return MatchResult(line.row_index, "无匹配", explanation="BA汇总及库中暂无双手按钮报价，请人工询价", currency="CNY")

    return None


def reviewed_matches(conn, lines):
    """Re-use locally reviewed F/G/H/units only. Prices are always read from the active database."""
    tesla_lines = [line for line in lines if line.general]
    if not tesla_lines:
        return {}
    pool = catalog(conn)
    has_cache = (CACHE/"review.json").exists() and (CACHE/"retrieved.json").exists()
    reviews = decisions() if has_cache else {}
    ranked = {tuple(k):v for k,v in json.loads((CACHE/"retrieved.json").read_text(encoding="utf8"))} if has_cache else {}
    output = {}
    for line in tesla_lines:
        hit = _domain_match(line, pool)
        if hit is not None:
            output[line.sheet, line.row_index] = hit
            continue
        k = key(line)
        if k in reviews:
            result, rows = evaluate(line, reviews[k], ranked.get(k, []), pool)
            if result:
                output[line.sheet, line.row_index] = result
    return output


# These are scope decisions for already reviewed Berlin F/G/H/unit combinations.
# Each replacement must independently occur in the current semantic shortlist.
PROXIES = {
    "Manual lift assist": (["高博智能提升装置"], "以300kg智能提升装置估算，不含轨道和夹具，载荷及助力方式待核"),
    "Robot": (["机器人本体（标配）"], "仅基础型，150–300kg、臂展2.0–2.9m，未确定型号"),
    "RIP": (["RIP气","RIP水加气"], "纯气与水加气两档中位，介质未定"),
    "Handling dressing": (["普通搬运管线包（带电线护套）"], "普通搬运，含安装，护套规格待核"),
    "Sealing dressing": (["机器人涂装、螺母柱、煤气、弧焊等辅管线包"], "以含安装的通用辅管线包估算，涂胶专用软管及加热配置未核"),
    "3D vision for sealing check": (["涂胶视觉检测设备"], "按一拖一涂胶视觉检测，未确认3D测高功能，可能低估"),
    "400VAC MPDP": (["PDP动力柜"], "按PDP动力柜，400V、主开关容量和回路数待核"),
    "Light Curtain (1650 mm)": (["SAFETY LIGHT CURTAIN 88 BEAM 1785mm"], "要求1650mm，参考1785mm，高135mm，仅供预算"),
    "IP67 Profinet Switch 16 Ports": (["百兆网管型PROFINET工业以太网交换机16口"], "协议与16口一致，未证实IP67"),
    "IP67 Ethernet Switch 16 Ports": (["SWITCH 16 PORT MANAGED ENET SW"], "16口以太网，未证实IP67"),
    "PSU": (["POWER SUPPLY UNIT 10A","POWER SUPPLY UNIT 20A"], "10A与20A两档中位，额定电流待核"),
    "Bus plug connect to HV bus bar": (["400A busbar Plug-in box","250A busbar Plug-in box"], "250A与400A插接箱中位，容量及母线接口待核"),
    "Primary Feed Process Power Cable": (["3*185+2*95 POWER CABLE","2*120+1*70 POWER CABLE"], "按米，3×185+2×95与2×120+1×70中位，芯数及截面待核"),
}
PROXIES["Light Courtain (1650 mm)"] = PROXIES["Light Curtain (1650 mm)"]


def budget_rule(f):
    if f.startswith("Sealing gun with pump"):
        extra = "，手持附加装置未计" if "+handheld" in f else ""
        return ["55加仑自动涂胶系统（线状轨迹胶）"], "暂按55加仑单泵单枪线状胶，容量待核"+extra
    if f.startswith("System seal kits"):
        return ["供胶泵密封组套","胶枪密封组套"], "暂按泵和枪各一套密封件，数量待核"
    return PROXIES.get(f)


def net(row):
    if row["tax_included"] not in (0,1):
        raise ValueError("税别未知")
    return row["unit_price"]/1.13 if row["tax_included"] else row["unit_price"]


def evaluate(line, review, ranked, groups):
    old, old_rows = previous(line,review,ranked,groups)
    rule = budget_rule(line.product)
    if (not review or tuple(review["signature"])!=key(line) or review["mode"]!="weak"
            or not rule or (old and old.tier!="弱匹配")):
        return old,old_rows
    names,note = rule
    units = {"each":{"NR","台","套","件","个","set","sets"},"meter":{"M","m","米"}}.get(line.unit,set())
    selected = []
    for name in names:
        if name not in dict(ranked):
            return old,old_rows
        rows = []
        seen = set()
        for r in groups.get(name,[]):
            if r["unit"] not in units or r["tax_included"] not in (0,1):
                continue
            if r["price_status"] not in ("成交价","本次报价","历史报价"):
                continue
            spec = r.get("spec") or ""
            if line.product=="Robot" and not spec.startswith("基础型"):
                continue
            if line.product=="Manual lift assist" and spec!="300kg":
                continue
            if line.product.startswith("Sealing gun with pump") and "单泵单枪" not in spec:
                continue
            if line.product=="3D vision for sealing check" and "一拖一" not in spec:
                continue
            if r["origin"]=="sap":
                po=(r["source_location"] or "").split(" 行")[0]
                if not r["qty"] or r["qty"]<=0 or (po and po in seen):
                    continue
                seen.add(po)
            rows.append(r)
        # Prefer BA汇总成交价 first, and avoid counting the same offer twice.
        rows = prefer_ba_deal(_one_unit(rows, line.unit))
        direct = [r for r in rows if r["tax_included"]==0]
        rows = direct or rows
        if not rows:
            return old,old_rows
        selected.append(rows)
    used = [r for group in selected for r in group]
    values = [net(r) for r in used]
    amount, formula = reference_price(used, values)
    if line.product.startswith("System seal kits"):
        parts = [reference_price(group, [net(r) for r in group])[0] for group in selected]
        if None in parts:
            return MatchResult(line.row_index, "弱匹配", explanation="密封件单项价差过大，请核价"), used
        amount = sum(parts)
        values = [amount]
        formula = "泵、枪分别估价后相加"
    tag = "含税折算" if any(r["tax_included"] for r in used) else "近似规格"
    if tag=="含税折算":
        note = "含税÷1.13，"+note
    src = "SAP" if all(r["origin"]=="sap" for r in used) else "报价"
    basis = f"{src} · {' / '.join(names)} · {formula}"
    bounds = min(values), max(values)
    result = MatchResult(line.row_index, "相似匹配" if amount is not None else "弱匹配",
        round(amount, 2) if amount is not None else None, bounds,
        [int(r["uid"][2:]) for r in used if r["origin"]=="quote"],
        basis, note if amount is not None else formula, "CNY", tax_included=0, unit=line.unit,
        sample_count=len(used), confidence_label=confidence(used, amount, bounds))
    result.budget_label = tag
    return result,used
