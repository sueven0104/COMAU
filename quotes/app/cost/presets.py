"""V13 总价科目定义、4 套历史项目比例模型（焊装/动力 × 国内/海外）、42 工种 Bottom-Up 默认配置及 FCA 映射。"""
from copy import deepcopy

# 严格对齐 XXX_Project_Cost_Summary_V13.xlsm -> Total Cost (D4:D23)
V13_ROWS = [
    {"key": "D4",  "row": 4,  "group": "Mechanical",   "group_cn": "机械",     "en": "Purchasing by Comau China",                      "cn": "国内采购及成套设备",       "kind": "direct",  "bucket": "material", "anchorable": True},
    {"key": "D5",  "row": 5,  "group": "Mechanical",   "group_cn": "机械",     "en": "Purchasing by Local Comau",                      "cn": "当地采购",               "kind": "direct",  "bucket": "material", "anchorable": True},
    {"key": "D6",  "row": 6,  "group": "Mechanical",   "group_cn": "机械",     "en": "Manufacturing",                                  "cn": "机械制造与加工",          "kind": "direct",  "bucket": "manufacturing", "anchorable": True},
    {"key": "D7",  "row": 7,  "group": "Mechanical",   "group_cn": "机械",     "en": "Mechanical Design",                              "cn": "机械设计与仿真",          "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D8",  "row": 8,  "group": "Mechanical",   "group_cn": "机械",     "en": "Installation&Commisson",                         "cn": "机械安装调试及测量吊装",   "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D9",  "row": 9,  "group": "Mechanical",   "group_cn": "机械",     "en": "Rob Programming",                                "cn": "机器人编程",             "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D10", "row": 10, "group": "Control",      "group_cn": "电气",     "en": "Material",                                       "cn": "电气物料与硬件",          "kind": "direct",  "bucket": "controls_mat", "anchorable": True},
    {"key": "D11", "row": 11, "group": "Control",      "group_cn": "电气",     "en": "Design(HW & SW & VC)",                           "cn": "电气设计及虚拟调试",       "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D12", "row": 12, "group": "Control",      "group_cn": "电气",     "en": "Installation&Commisson",                         "cn": "电气安装与现场调试",       "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D13", "row": 13, "group": "Mech&Control", "group_cn": "机电总包", "en": "Installation Turnkey Supplier",                  "cn": "机电安装总包",            "kind": "direct",  "bucket": "other",    "anchorable": False},
    {"key": "D14", "row": 14, "group": "Turnkey",      "group_cn": "设备总包", "en": "Turnkey Supplier(Mechanical,EMS&FDS&Conveyor)",  "cn": "设备总包（EMS/FDS/输送）", "kind": "direct",  "bucket": "material", "anchorable": True},
    {"key": "D15", "row": 15, "group": "Management",   "group_cn": "项目管理", "en": "Project Management",                             "cn": "项目管理",               "kind": "direct",  "bucket": "labour",   "anchorable": False},
    {"key": "D16", "row": 16, "group": "Others",       "group_cn": "其他费用", "en": "Others(Quality,shippment,training)",             "cn": "其他费用（质保/质量/运输/培训）", "kind": "direct", "bucket": "other", "anchorable": False},
    {"key": "D17", "row": 17, "group": "Others",       "group_cn": "其他费用", "en": "Spare parts",                                    "cn": "备件",                   "kind": "direct",  "bucket": "material", "anchorable": True},
    {"key": "D18", "row": 18, "group": "Others",       "group_cn": "其他费用", "en": "Financial cost",                                 "cn": "财务费用",               "kind": "direct",  "bucket": "other",    "anchorable": False},
    {"key": "D19", "row": 19, "group": "Others",       "group_cn": "其他费用", "en": "Bidding Cost",                                   "cn": "投标费用",               "kind": "direct",  "bucket": "other",    "anchorable": False},
    {"key": "D20", "row": 20, "group": "Allowances",   "group_cn": "附加费",   "en": "Inflation",                                      "cn": "通货膨胀",               "kind": "formula", "bucket": "allowances", "anchorable": False},
    {"key": "D21", "row": 21, "group": "Allowances",   "group_cn": "附加费",   "en": "Custom Duties for oversea",                      "cn": "海外税费",               "kind": "formula", "bucket": "duties",   "anchorable": False},
    {"key": "D22", "row": 22, "group": "Allowances",   "group_cn": "附加费",   "en": "Contingency(ECR term in RFQ)",                   "cn": "风险准备金",             "kind": "formula", "bucket": "allowances", "anchorable": False},
    {"key": "D23", "row": 23, "group": "Allowances",   "group_cn": "附加费",   "en": "Overhead (1.49% of project volume)",             "cn": "间接费用",               "kind": "formula", "bucket": "allowances", "anchorable": False},
]

DIRECT_ROW_KEYS = [r["key"] for r in V13_ROWS if r["kind"] == "direct"]
FORMULA_ROW_KEYS = [r["key"] for r in V13_ROWS if r["kind"] == "formula"]
ROW_BY_KEY = {r["key"]: r for r in V13_ROWS}

# 18 个 China&IC FCA 分项（与原版 V13 China&IC FCA 第 10..28 行一一对应，第 24 行为 Sub-total）
FCA_COMPONENTS = [
    {"id": 1,  "row": 10, "en": "Material (Mechanical Machining & Commercial parts)", "cn": "机械制造与机加件",       "best_dis": 0.90, "bid_dis": 0.85, "group": "material"},
    {"id": 2,  "row": 11, "en": "Material (Mechanical Equipment)",                    "cn": "机械大型外购设备",       "best_dis": 0.87, "bid_dis": 0.85, "group": "material"},
    {"id": 3,  "row": 12, "en": "Control material",                                   "cn": "电气物料",              "best_dis": 0.90, "bid_dis": 0.89, "group": "material"},
    {"id": 4,  "row": 13, "en": "Control Manpower",                                   "cn": "电气设计+安装调试+TL",   "best_dis": 0.90, "bid_dis": 0.89, "group": "labor"},
    {"id": 5,  "row": 14, "en": "Robot Manpower",                                     "cn": "机器人编程+TL",         "best_dis": 0.80, "bid_dis": 0.65, "group": "labor"},
    {"id": 6,  "row": 15, "en": "Mechanical Design",                                  "cn": "机械设计+TL",           "best_dis": 0.80, "bid_dis": 0.65, "group": "labor"},
    {"id": 7,  "row": 16, "en": "Mechanical Installation",                            "cn": "机械安装（厂内+现场）",  "best_dis": 0.80, "bid_dis": 0.70, "group": "labor"},
    {"id": 8,  "row": 17, "en": "Mechanical commissioning & Engineer support",        "cn": "机械调试+工程支持",      "best_dis": 0.75, "bid_dis": 0.70, "group": "labor"},
    {"id": 9,  "row": 18, "en": "PM/SCL/Measurement/Training/Standby",                "cn": "PM/SCL/测量/培训/陪产", "best_dis": 0.50, "bid_dis": 0.65, "group": "labor"},
    {"id": 10, "row": 19, "en": "Installation/Commissioning Turnkey",                 "cn": "安装调试总包",          "best_dis": 1.00, "bid_dis": 1.00, "group": "labor"},
    {"id": 11, "row": 20, "en": "Spare parts/Plant rental/Packing/Shipping/Others",   "cn": "备件/包装运输/辅材/其他", "best_dis": 1.00, "bid_dis": 1.00, "group": "other"},
    {"id": 12, "row": 21, "en": "Financial cost",                                     "cn": "财务费用",              "best_dis": 0.90, "bid_dis": 0.75, "group": "other"},
    {"id": 13, "row": 22, "en": "Bidding cost",                                       "cn": "投标费用",              "best_dis": 0.90, "bid_dis": 0.75, "group": "other"},
    {"id": 14, "row": 23, "en": "Deviation (If any)",                                 "cn": "机会与风险偏差",         "best_dis": 1.00, "bid_dis": 1.00, "group": "deviation"},
    {"id": 15, "row": 25, "en": "Overheads / QC / Warranty",                          "cn": "间接费/质量/质保",       "best_dis": 1.00, "bid_dis": 1.00, "group": "overhead"},
    {"id": 16, "row": 26, "en": "Inflation cost",                                     "cn": "通货膨胀",              "best_dis": 1.00, "bid_dis": 1.00, "group": "overhead"},
    {"id": 17, "row": 27, "en": "Contingency",                                        "cn": "风险准备金",            "best_dis": 1.00, "bid_dis": 1.00, "group": "overhead"},
    {"id": 18, "row": 28, "en": "Tax&Duty",                                           "cn": "海外税费",              "best_dis": 1.00, "bid_dis": 1.00, "group": "overhead"},
]

# 4 套基于真实历史项目表格沉淀的成本模型（均按 V13 表尾公式闭环校验）
# - 焊装·海外：严格取自 UB SUB / BS / ML / RPC 4 个真实焊装包的加权实绩均值
# - 焊装·国内：基于焊装工艺结构剔除海外税费、海外外派差旅与海外高人工溢价
# - 动力·国内：严格取自 7 个真实动力项目（DF VOLVO Trans ~ JMH 1.5/1.8L）加权实绩 + V13 表尾公式
# - 动力·海外：基于动力国内结构叠加海外现场安装调试、差旅、海运、财务及海外税费
PRESETS = {
    "biw_overseas": {
        "id": "biw_overseas",
        "business": "biw",
        "region": "overseas",
        "title": "焊装项目 · 海外交付",
        "subtitle": "基于 UB SUB / BS / ML / RPC 4 包实绩加权均值（V13 全成本口径）",
        "default_anchor_rows": ["D4", "D10"],
        "default_anchor_amount": 15_700_000.0,
        "direct_weights": {
            "D4":  6.86,
            "D5":  0.00,
            "D6":  6.52,
            "D7":  5.06,
            "D8":  12.43,
            "D9":  10.99,
            "D10": 8.85,
            "D11": 1.44,
            "D12": 15.38,
            "D13": 0.00,
            "D14": 0.00,
            "D15": 7.04,
            "D16": 7.60,
            "D17": 0.00,
            "D18": 1.90,
            "D19": 0.93,
        },
        "rates": {
            "inflation": 0.01,
            "duty_rate": 0.1375,   # 4包实绩：Custom Duties / Direct = 11.69% / 84.99% = 13.75%
            "contingency": 0.01,
            "overhead": 0.0149,
            "margin": 0.13,
            "vat_rate": 0.13,
            "warranty_rate": 0.0025,
            "quality_rate": 0.0020,
        },
        "fx": {"eur_cny": 7.694, "usd_cny": 7.20},
        "robot_qty": 40,
        "plc_qty": 4,
    },
    "biw_domestic": {
        "id": "biw_domestic",
        "business": "biw",
        "region": "domestic",
        "title": "焊装项目 · 国内交付",
        "subtitle": "保留焊装集成工艺，剔除海外关税与外派高工价溢价（V13 口径）",
        "default_anchor_rows": ["D4", "D10"],
        "default_anchor_amount": 12_000_000.0,
        "direct_weights": {
            "D4":  18.00,
            "D5":  0.00,
            "D6":  12.00,
            "D7":  6.50,
            "D8":  9.50,
            "D9":  8.50,
            "D10": 14.00,
            "D11": 3.00,
            "D12": 11.00,
            "D13": 0.00,
            "D14": 0.00,
            "D15": 6.00,
            "D16": 5.00,
            "D17": 1.00,
            "D18": 0.80,
            "D19": 0.70,
        },
        "rates": {
            "inflation": 0.01,
            "duty_rate": 0.0,
            "contingency": 0.01,
            "overhead": 0.0149,
            "margin": 0.13,
            "vat_rate": 0.13,
            "warranty_rate": 0.0025,
            "quality_rate": 0.0020,
        },
        "fx": {"eur_cny": 7.694, "usd_cny": 7.20},
        "robot_qty": 24,
        "plc_qty": 3,
    },
    "powertrain_domestic": {
        "id": "powertrain_domestic",
        "business": "powertrain",
        "region": "domestic",
        "title": "动力项目 · 国内交付",
        "subtitle": "基于 7 个动力总成项目（VOLVO/FCA/GEELY/GETRAG/JF/JMH）实绩均值 + V13 表尾",
        "default_anchor_rows": ["D4", "D10"],
        "default_anchor_amount": 35_000_000.0,
        "direct_weights": {
            "D4":  49.34,
            "D5":  0.00,
            "D6":  13.04,
            "D7":  5.29,
            "D8":  6.23,
            "D9":  0.00,
            "D10": 14.88,
            "D11": 1.94,
            "D12": 3.59,
            "D13": 0.00,
            "D14": 0.00,
            "D15": 0.94,
            "D16": 3.98,
            "D17": 0.77,
            "D18": 0.50,
            "D19": 0.30,
        },
        "rates": {
            "inflation": 0.01,
            "duty_rate": 0.0,
            "contingency": 0.01,
            "overhead": 0.0149,
            "margin": 0.13,
            "vat_rate": 0.13,
            "warranty_rate": 0.0114,  # 7个动力项目实际质保均值 ~1.14%
            "quality_rate": 0.0024,
        },
        "fx": {"eur_cny": 7.694, "usd_cny": 7.20},
        "robot_qty": 2,
        "plc_qty": 4,
    },
    "powertrain_overseas": {
        "id": "powertrain_overseas",
        "business": "powertrain",
        "region": "overseas",
        "title": "动力项目 · 海外交付",
        "subtitle": "基于动力总成实绩结构，叠加海外现场安装调试、差旅、海运与海外税费（V13 口径）",
        "default_anchor_rows": ["D4", "D10"],
        "default_anchor_amount": 30_000_000.0,
        "direct_weights": {
            "D4":  43.50,
            "D5":  0.00,
            "D6":  11.50,
            "D7":  5.00,
            "D8":  9.00,
            "D9":  0.00,
            "D10": 13.00,
            "D11": 2.00,
            "D12": 6.50,
            "D13": 0.00,
            "D14": 0.00,
            "D15": 2.50,
            "D16": 5.50,
            "D17": 0.80,
            "D18": 1.50,
            "D19": 0.50,
        },
        "rates": {
            "inflation": 0.01,
            "duty_rate": 0.12,
            "contingency": 0.01,
            "overhead": 0.0149,
            "margin": 0.13,
            "vat_rate": 0.13,
            "warranty_rate": 0.0114,
            "quality_rate": 0.0024,
        },
        "fx": {"eur_cny": 7.694, "usd_cny": 7.20},
        "robot_qty": 2,
        "plc_qty": 4,
    },
}

# 42 个 V13 Total Manpower & Make or buy 工种（与原版 V13 第 7 页行号 4..43, 45..46 完全一致）
# 每个条目包含：row, stage, cn, en, cost_row(归入 Total Cost 的哪一行),
# default_rates=[上海, 大连, 昆山, 国内外购, 海外外购], default_shares=[5地占比], overseas_travel(是否适用海外差旅),
# site_allowance_deduct(已含国内70补贴，海外只加差额)
BOTTOMUP_JOBS = [
    # 机械设计 -> D7
    {"row": 4,  "stage": "机械设计", "cn": "机械设计 3D&2D",     "en": "Mech Design 3D&2D",          "cost_row": "D7",  "rates": [210, 168, 183, 105, 189], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 5,  "stage": "机械设计", "cn": "仿真与离线编程",     "en": "Simulation/OLP",             "cost_row": "D7",  "rates": [210, 168, 183, 130, 234], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 6,  "stage": "机械设计", "cn": "机械虚拟调试 VC",    "en": "Mechanical VC",              "cost_row": "D7",  "rates": [210, 168, 183, 175, 315], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 7,  "stage": "机械设计", "cn": "布局与工艺支持",     "en": "Layout & Process Support",   "cost_row": "D7",  "rates": [210, 168, 183, 130, 234], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 8,  "stage": "机械设计", "cn": "标准化支持 GSD",     "en": "GSD / Standards",            "cost_row": "D7",  "rates": [340, 272, 296, 211, 380], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    # 电气设计 -> D11
    {"row": 9,  "stage": "电气设计", "cn": "电气硬件设计 HW",    "en": "Control Design HW",          "cost_row": "D11", "rates": [230, 184, 200, 135, 243], "shares": [0.3, 0.0, 0.0, 0.7, 0.0], "travel": False, "deduct": False},
    {"row": 10, "stage": "电气设计", "cn": "电气软件设计 SW",    "en": "Control Design SW",          "cost_row": "D11", "rates": [230, 184, 200, 135, 243], "shares": [0.3, 0.0, 0.0, 0.7, 0.0], "travel": False, "deduct": False},
    {"row": 11, "stage": "电气设计", "cn": "电气虚拟调试 VC",    "en": "Control Design VC",          "cost_row": "D11", "rates": [230, 184, 200, 170, 306], "shares": [0.3, 0.0, 0.0, 0.7, 0.0], "travel": False, "deduct": False},
    # 厂内安装调试 -> D8 / D9 / D12
    {"row": 12, "stage": "厂内安装调试", "cn": "机械安装（厂内）", "en": "Mech Installation in Comau", "cost_row": "D8",  "rates": [165, 132, 144, 55,  99],  "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 13, "stage": "厂内安装调试", "cn": "机械调试（厂内）", "en": "Mech Commission in Comau",   "cost_row": "D8",  "rates": [195, 156, 170, 55,  99],  "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 14, "stage": "厂内安装调试", "cn": "机器人编程（厂内）","en": "Rob Programming in Comau",   "cost_row": "D9",  "rates": [330, 264, 287, 160, 288], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 15, "stage": "厂内安装调试", "cn": "电气安装（厂内）", "en": "Control Install in Comau",   "cost_row": "D12", "rates": [165, 132, 144, 65,  117], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 16, "stage": "厂内安装调试", "cn": "电气支持（厂内）", "en": "Electrical Support in Comau","cost_row": "D12", "rates": [300, 240, 261, 170, 306], "shares": [0.2, 0.0, 0.0, 0.8, 0.0], "travel": False, "deduct": False},
    {"row": 17, "stage": "厂内安装调试", "cn": "电气调试（厂内）", "en": "Control Comm in Comau",      "cost_row": "D12", "rates": [300, 240, 261, 170, 306], "shares": [0.2, 0.0, 0.0, 0.8, 0.0], "travel": False, "deduct": False},
    # 客户现场 -> D8 / D9 / D12
    {"row": 18, "stage": "客户现场", "cn": "机械安装（现场）",   "en": "Mech Installation on site",  "cost_row": "D8",  "rates": [165, 132, 144, 55,  150], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 19, "stage": "客户现场", "cn": "机械调试（现场）",   "en": "Mech Commission on site",    "cost_row": "D8",  "rates": [195, 156, 170, 55,  150], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": True,  "deduct": True},
    {"row": 20, "stage": "客户现场", "cn": "机器人编程（现场）", "en": "Rob Programming on site",    "cost_row": "D9",  "rates": [330, 264, 287, 160, 300], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": True,  "deduct": True},
    {"row": 21, "stage": "客户现场", "cn": "电气安装（现场）",   "en": "Control Install on site",    "cost_row": "D12", "rates": [165, 132, 144, 65,  150], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 22, "stage": "客户现场", "cn": "电气支持（现场）",   "en": "Electrical Support on site", "cost_row": "D12", "rates": [300, 240, 261, 170, 300], "shares": [0.2, 0.0, 0.0, 0.8, 0.0], "travel": True,  "deduct": True},
    {"row": 23, "stage": "客户现场", "cn": "电气调试（现场）",   "en": "Control Comm on site",       "cost_row": "D12", "rates": [300, 240, 261, 170, 300], "shares": [0.2, 0.0, 0.0, 0.8, 0.0], "travel": True,  "deduct": True},
    # 项目管理 -> D15
    {"row": 24, "stage": "项目管理", "cn": "机械负责人（厂内）", "en": "Mech TL in Comau",           "cost_row": "D15", "rates": [360, 288, 313, 223, 401], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 25, "stage": "项目管理", "cn": "国内机械现场支持",   "en": "Support on site in China",   "cost_row": "D15", "rates": [280, 224, 244, 174, 313], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 26, "stage": "项目管理", "cn": "海外机械现场支持",   "en": "Support on site Oversea",    "cost_row": "D15", "rates": [210, 168, 183, 130, 234], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 27, "stage": "项目管理", "cn": "项目经理（厂内）",   "en": "PM in Comau",                "cost_row": "D15", "rates": [390, 312, 339, 242, 436], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 28, "stage": "项目管理", "cn": "项目经理（国内现场）","en": "PM on site in China",        "cost_row": "D15", "rates": [460, 368, 400, 285, 513], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 29, "stage": "项目管理", "cn": "项目经理（海外现场）","en": "PM on site Oversea",         "cost_row": "D15", "rates": [390, 312, 339, 242, 436], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 30, "stage": "项目管理", "cn": "施工经理（厂内）",   "en": "SM in Comau",                "cost_row": "D15", "rates": [260, 208, 226, 161, 290], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 31, "stage": "项目管理", "cn": "施工经理（国内现场）","en": "SM on site in China",        "cost_row": "D15", "rates": [330, 264, 287, 205, 369], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 32, "stage": "项目管理", "cn": "施工经理（海外现场）","en": "SM on site Oversea",         "cost_row": "D15", "rates": [260, 208, 226, 161, 290], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 33, "stage": "项目管理", "cn": "安全管理（国内）",   "en": "EHS on site in China",       "cost_row": "D15", "rates": [150, 120, 131, 93,  167], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 34, "stage": "项目管理", "cn": "安全管理（海外）",   "en": "EHS on site Oversea",        "cost_row": "D15", "rates": [220, 176, 191, 136, 245], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 35, "stage": "项目管理", "cn": "电气负责人（厂内）", "en": "Control TL in Comau",        "cost_row": "D15", "rates": [325, 260, 283, 202, 364], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 36, "stage": "项目管理", "cn": "电气负责人（国内）", "en": "Control TL on site in China","cost_row": "D15", "rates": [329, 263, 286, 204, 367], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 37, "stage": "项目管理", "cn": "电气负责人（海外）", "en": "Control TL on site Oversea", "cost_row": "D15", "rates": [325, 260, 283, 202, 364], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 38, "stage": "项目管理", "cn": "机器人负责人（厂内）","en": "Robot TL in Comau",          "cost_row": "D15", "rates": [260, 208, 226, 161, 290], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 39, "stage": "项目管理", "cn": "机器人负责人（国内）","en": "Robot TL on site in China",  "cost_row": "D15", "rates": [330, 264, 287, 205, 369], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 40, "stage": "项目管理", "cn": "机器人负责人（海外）","en": "Robot TL on site Oversea",   "cost_row": "D15", "rates": [260, 208, 226, 161, 290], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    {"row": 41, "stage": "项目管理", "cn": "供应链协调（国内）", "en": "SCL on site in China",       "cost_row": "D15", "rates": [285, 228, 248, 177, 319], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 42, "stage": "项目管理", "cn": "供应链协调（海外）", "en": "SCL on site Oversea",        "cost_row": "D15", "rates": [355, 284, 309, 220, 396], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": True,  "deduct": False},
    # 培训与陪产 -> D16
    {"row": 43, "stage": "培训与陪产", "cn": "客户培训",         "en": "Training",                   "cost_row": "D16", "rates": [313, 250, 272, 194, 349], "shares": [1.0, 0.0, 0.0, 0.0, 0.0], "travel": False, "deduct": False},
    {"row": 45, "stage": "培训与陪产", "cn": "国内陪产",         "en": "Stand by in China",          "cost_row": "D16", "rates": [190, 152, 165, 128, 230], "shares": [0.0, 0.0, 0.0, 1.0, 0.0], "travel": False, "deduct": False},
    {"row": 46, "stage": "培训与陪产", "cn": "海外陪产",         "en": "Stand by oversea",           "cost_row": "D16", "rates": [285, 228, 248, 180, 250], "shares": [0.0, 0.0, 0.0, 0.0, 1.0], "travel": False, "deduct": False},
]

# Top-Down -> Total Manpower & Make or buy 拆分权重（仅用于把 Top-Down 金额无损映射到 V13 第 7 页，使第 1/2/4 页严格闭环）
TOPDOWN_MANPOWER_SPLIT = {
    "D7":  {4: 0.48, 5: 0.30, 6: 0.10, 7: 0.09, 8: 0.03},
    "D8_domestic": {12: 0.24, 13: 0.18, 18: 0.28, 19: 0.20, 49: 0.04, 51: 0.06},
    "D8_overseas": {12: 0.18, 13: 0.12, 18: 0.34, 19: 0.26, 50: 0.04, 52: 0.06},
    "D9_domestic": {14: 0.35, 20: 0.65},
    "D9_overseas": {14: 0.25, 20: 0.75},
    "D11": {9: 0.32, 10: 0.40, 11: 0.28},
    "D12_domestic": {15: 0.14, 16: 0.08, 17: 0.18, 21: 0.22, 22: 0.10, 23: 0.28},
    "D12_overseas": {15: 0.10, 16: 0.06, 17: 0.14, 21: 0.26, 22: 0.12, 23: 0.32},
    "D15_domestic": {24: 0.14, 25: 0.08, 27: 0.22, 28: 0.12, 30: 0.08, 31: 0.10, 33: 0.04, 35: 0.08, 36: 0.06, 38: 0.04, 39: 0.02, 41: 0.02},
    "D15_overseas": {24: 0.10, 26: 0.08, 27: 0.16, 29: 0.16, 30: 0.06, 32: 0.14, 34: 0.05, 35: 0.06, 37: 0.08, 38: 0.03, 40: 0.05, 42: 0.03},
    # D16 中先扣除质保 F47 与质量 F48 后，剩余金额按此比例分配至培训、包装运输、陪产、辅材、认证
    "D16_rem_domestic": {43: 0.12, 44: 0.46, 45: 0.22, 53: 0.15, 54: 0.05},
    "D16_rem_overseas": {43: 0.08, 44: 0.56, 46: 0.20, 53: 0.10, 54: 0.06},
}

OVERSEAS_TRAVEL_RATE = round(680 / 8 + 7800 / 240 + 4200 / 720 + 280 / 8, 4)  # 158.3333 CNY/h
DOMESTIC_SITE_ALLOWANCE = 70.0


def get_presets_payload() -> dict:
    from .engineering import engineering_defaults
    presets = deepcopy(PRESETS)
    for preset in presets.values():
        preset["engineering"] = engineering_defaults(preset["business"], preset["region"])
    return {
        "rows": deepcopy(V13_ROWS),
        "presets": presets,
        "bottomup_jobs": deepcopy(BOTTOMUP_JOBS),
        "fca_components": deepcopy(FCA_COMPONENTS),
        "travel_rate": OVERSEAS_TRAVEL_RATE,
        "domestic_site_allowance": DOMESTIC_SITE_ALLOWANCE,
    }
