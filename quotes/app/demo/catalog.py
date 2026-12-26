"""路演设备目录。沿用技术名称和规格，交易、供方和价格均为模拟数据。"""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Product:
    family: int
    category: str
    name: str
    spec: str
    price: float
    unit: str


# 基础询价清单和四份主机厂表共用这些规格。保留原路演成本试算的模拟成交单价。
FAMILIES = ("运动", "输送", "机器人", "铆接", "焊装", "电气", "夹具", "工程", "工艺", "检测")
_CATALOG = """
0|7-Axis|七轴滑台|AX6 行程6000mm 负载1000kg|117405.65|套
0|AGV|AGV控制台，调度系统+工控机|AGV12 12车调度|59000|套
0|Shuttle/Turntable 转台|转台|RT2 双工位 直径3200mm|96170.5|套
0|Hoist 吊具|车门总成下线吊具|HT8 额定800kg|46500|套
0|7-Axis|机器人七轴（含底座）|AX9 行程9000mm 负载1500kg|158000|套
1|Roller bed 滚床|高速固定滚床|RF5 长5000mm|48500|套
0|NC|NC控制柜|NC5 五轴联控|35200|套
0|Windmill|风车转台本体|WM4 四面伺服定位|137000|套
1|Roller bed 滚床|升降滚床|RB5 长5000mm 载重1500kg|54819.45|套
1|Roller bed_Power bed|Fixed Power Roller Bed|PB4 长4000mm|37315.33|套
1|Roller conveyor|积放辊道输送机|RC3 3000mm|22084.28|段
1|APC Conveyor|APC输送线|APC8 双链 8m|73200|段
1|EMS|直轨|EMS6 悬挂输送 6000mm|4800|段
1|MFG_Skid Pallet|Skid|SK5 车身滑橇 5000mm|13442.47|套
1|Small pallet|机舱线Small pallet输送系统|PL2 托盘长2200mm|74000|套
1|MFG_料箱|料架小车|BX1 1200mm|1200|个
1|Framing|内外总拼康采恩框架维保|FR2 双侧框架 年度维保|14200|项
2|Robot 机器人|机器人本体|RB210 210kg 臂展2700mm|234054.59|台
2|Robot 机器人|机器人系统（含选配）|RB210 210kg 臂展2700mm 含安装调试|258000|套
2|Robot 机器人|机器人控制柜|RC210 400V|34580.49|台
2|MFG_机器人底座|机器人底座|BS8 高800mm|7720.68|套
2|Cobot|协作机器人|CO12 12kg 臂展1300mm|93600|台
2|Dressing 管线包|钢点焊管线包|DR6 六轴耐磨|15192.37|套
2|Tool Changer 换枪盘|换枪盘|TC2 自动快换 额定200kg|25974.73|套
2|TCP|TCP|TCP3 三点校准|15400|套
2|Spare Parts 备件维保|传感备件|SP6 机器人位置传感器|2900|套
3|Rivet|气动拉铆枪|RV40 40kN|52545.68|把
3|SPR|SPR枪|SPR8 喉深800mm|131761.61|套
3|FSPR 自冲铆接|FSPR 自冲铆接系统|FS50 50kN|186000|套
3|FDS 自流钻|FDS自流钻系统|FD6 M6|139000|套
3|RSR SPRP 一体铆焊|RSR SPRP 一体铆焊系统|RS2 伺服送铆|226000|套
3|Clinch|自动Clinch|CL8 无铆钉压铆 80kN|72500|台
3|Feeder|自动送钉机|FE6 M6|17588.15|台
3|Punch|气液增压冲孔枪|PU8 直径8mm|36800|套
3|Rivet|电动拉铆枪|BR6 6mm|9900|把
4|Welding Gun 焊枪|电伺服焊枪|WG6 C型 600mm|69249.41|把
4|Arc Welding|自动MIG焊机|AW5 500A|47800|台
4|Tip Dresser 修磨器|固定修磨器|TD2 双面电极帽修磨|13032.7|套
4|Stud|自动钢螺柱焊 一拖一|SW8 M8|125400|套
4|Nut welding|手动中频凸焊机 M8螺母 带送料机|NW8 M8|87600|台
4|Arplas|Arplas钢焊枪 含焊机|AP3 三层板|131000|套
4|Control|中频焊接控制器 一拖一|WT1 1000Hz|31953.13|台
4|REW 摩擦焊|摩擦焊系统|RE4 4mm|146000|套
4|Timer|自动钢点焊机|WT2 逆变式 150kVA|72500|台
5|Cable 线缆|控制柜至行走轴电机电源及编码器电缆|CB15 15m 屏蔽|1199.26|根
5|Control|PLC控制柜|PLC32 32点|37979.98|台
5|Safety|安全光栅|SL1 保护高1200mm|4515.82|套
5|Monitor|工位监视屏|MP24 24寸|3470.17|台
5|Roller door|Roller door|RD3 快速卷帘门 3000mm|19372.73|套
5|Fence|围栏|FN2 安全防护 高2000mm|622.45|米
5|RIP/HIP 单元|RIP 水气|WH4 四路 带流量监控|9300|套
5|Software|软件|SC16 产线监控软件授权 16工位|27238.72|套
6|Pneumatic_Clamp|夹紧缸|PC40 缸径40mm|1686.72|个
6|MFG_TOS抓手|侧围内板线抓手均价，整包|GR3 含装配调试|42500|套
6|Pneumatic_Pneumatic|真空发生器|VI16 16L/min|380|个
6|Zero-point 零点定位|零点快换模块|ZP20 锁紧力20kN|6040.11|套
6|MFG_TOS抓手|车门抓手|GR2 双工位|31440.54|套
6|MFG_八角管|十字连接件 CROSS CONNECTOR SW80|OC80 八角管 80mm|680|件
6|Floating unit|浮动单元|FU5 XY补偿5mm|6500|个
6|Carbon fiber|碳纤维抓手组件|CF2 长2000mm|12200|套
6|Pressing Tabletop|单套换模框架|PT5 台面宽1500mm|39200|套
7|Commercial 商务费用|机器人调试|RB210 现场调试 标准班次8h|2600|人天
7|Service|额外车型调试|SV1 机器人离线编程|2200|人天
7|Installation|人工|IN1 机器人现场安装 地脚固定|4300|台
7|Commercial 商务费用|包装运输费|LG8 木箱包装 8吨整车|6617.57|车
7|3rd Party Certification|CSA认证|CE2 双工位|38000|项
7|Steel structure|焊装APC钢平台 制造|SS5 高5000mm|13200|吨
7|Room 房体|弧焊房|RM4 4m隔间|76500|套
7|Exhaust 除尘|弧焊房中央除尘设备|EX6 6000m3/h|80942.5|套
7|Robot 机器人|机器人维保|RB210 年度点检|5300|台
7|Commercial 商务费用|培训|RB210 机器人操作培训|2400|人天
8|Sealing 涂胶|55加仑自动涂胶系统（线状轨迹胶）|SL55 55加仑 双泵|140412.72|套
8|Sealing 涂胶|5加仑自动涂胶系统（线状轨迹胶）|SL5 5加仑 单泵|71654.12|套
8|Tooling 工具刀具|直柄麻花钻|DT8 直径8mm|85|支
8|Tightening 拧紧工具|电动拧紧轴|TT80 80Nm|23314.89|套
8|Deburring|自动打磨设备|DB6 去毛刺 6000rpm|53500|套
8|Grinding|侧围飞溅打磨设备|GD2 2kW|17500|台
8|Hemming 滚边|Hemming Head滚边头|HM3 柔性三轮|66825.56|套
8|Lubrication|润滑系统|LB8 八路|6800|套
8|Cutting|侧围切边左右侧|CT3 长3000mm|46000|套
9|Laser 激光|高功率激光焊接系统-激光器|LS6 6kW|335000|台
9|Vision 视觉|抓件视觉引导|VS3 双目3D|94958.09|套
9|Sensor|电感式接近传感器M18|SN18 M18|175.95|只
9|Gauge 检具|检具|GA2 双基准|41045.73|套
9|3D scanning|三维扫描仪|SC4 精度0.04mm|179212.76|台
9|Marking 打码|激光打刻系统|MK20 20W|32500|套
9|PE Stamp|伺服冲孔枪|PS12 孔径12mm|15800|台
9|Ultrasonic|自动超声波检测系统|UT5 5MHz|13500|套
9|其他|轨道清洁装置|PK4 双刷头|3800|套
"""


# 仅用于比价和检索，避免将相近设备、备件和服务全部塞进三份基础清单。
_HISTORY = """
0|7-Axis|七轴滑台|AX4 行程4000mm 负载800kg|89000|套
0|7-Axis|机器人七轴（含底座）|AX12 行程12000mm 负载1500kg|189000|套
0|7-Axis|七轴增高座|AB5 高500mm|8600|套
0|7-Axis|七轴维保服务|AS1 年度点检|2200|次
0|Shuttle/Turntable 转台|三面转台|RT3 伺服定位|125000|套
0|Hoist 吊具|顶盖下线吊具|HT4 额定400kg|25300|套
0|Hoist 吊具|组合式起重机|HC10 额定1000kg|89000|套
0|NC Locator|3轴NC定位器|NL3 行程400mm|28000|套
1|Roller bed 滚床|无动力滚床|RN3 长3000mm|12300|套
1|Roller bed 滚床|高速升降滚床|RL4 长4000mm 载重1200kg|63500|套
1|APC Conveyor|DRIVEN HEAD|APD 牵引驱动 7.5kW|26000|套
1|APC Conveyor|CHAIN TENSIONER|APT 张紧行程250mm|7800|套
1|Logistics|电动叉车|FL3 载重3t|85000|台
2|Robot 机器人|机器人本体（标配）|RB165 165kg 臂展2600mm|187000|台
2|Robot 机器人|机器人本体（含点焊选配）|RW210 210kg 点焊驱动|253000|台
2|Robot 机器人|搬运机器人|RH120 120kg 臂展2500mm|165000|台
2|Robot 机器人|点焊机器人|RW165 165kg 臂展2650mm|205000|台
2|Robot 机器人|重载机器人-加长型|RH300 300kg 臂展3200mm|365000|台
2|Robot 机器人|机器人系统|RS180 180kg 含控制柜及示教器|215000|套
0|7-Axis|机器人带外部行走轴|RT180 180kg 行程8000mm|328000|套
2|Robot 机器人|示教器线缆|RC10 长10m|2600|根
2|Robot 机器人|外部轴驱动|RDX 7.5kW|18500|套
2|Tool Changer 换枪盘|换枪盘(R侧)|TCR 机器人侧 额定150kg|14500|套
2|Tool Changer 换枪盘|换枪盘(T侧)|TCT 工具侧 额定150kg|9700|套
2|Tool Changer 换枪盘|人工焊枪换枪盘|TCM 手动快换|7800|套
2|Dressing 管线包|搬运管线包|DRH 六轴 载重165kg|11200|套
2|Dressing 管线包|在线测量管线包|DRM 含信号线|14100|套
3|Rivet|气动抽芯拉铆枪|BR5 4.8mm|7800|把
3|SPR|SPR枪主轴|SP50 50kN|37500|套
4|Welding Gun 焊枪|气伺服焊枪|WP5 X型 500mm|52000|把
4|Welding Gun 焊枪|钢点焊伺服焊钳|WC4 C型 400mm|58500|把
4|Welding Gun 焊枪|电极帽 大|CAP16 直径16mm|45|个
4|RESW 塞钉焊|塞钉焊+Feeder|RS6 6mm|158000|套
4|Tip Dresser 修磨器|修磨换帽一体机|TD4 双面修磨 自动换帽|32500|套
4|Tip Dresser 修磨器|摆臂修磨器|TD3 气动摆臂|18200|套
4|Arc Welding|清枪剪丝机|AWC 双刀|15600|台
5|Cable 线缆|焊枪编码器及信号电缆|CB20 20m|3230|套
5|RIP/HIP 单元|HIP 水气|WH2 两路 带压力监控|6850|套
5|Safety|安全光栅（1400-1600MM）|SL15 保护高1500mm|5150|套
6|Pneumatic_Clamp|勾销缸|PC32 缸径32mm|1500|个
6|Pneumatic_Power Clamp|强力夹紧器|PCL63 缸径63mm|2371.97|个
8|Tooling 工具刀具|扳手披头|BT6 内六角 6mm|55|支
8|Tooling 工具刀具|机用丝锥|TAP8 M8|92|支
8|Tooling 工具刀具|板牙|DIE6 M6|70|个
8|Tooling 工具刀具|螺栓扭矩检测扳手|TW1 20-100Nm|1280|把
8|Tooling 工具刀具|SPR头高仪|HG1 分辨率0.01mm|3850|套
8|Tightening 拧紧工具|自动拧紧枪|TG50 50Nm|21800|把
8|Sealing 涂胶|55加仑手动涂胶系统|SM55 55加仑 单泵单枪|68900|套
8|Sealing 涂胶|5加仑手动涂胶系统|SM5 5加仑 单泵单枪|38500|套
8|Sealing 涂胶|自动涂胶系统|SA20 20L 定量阀|91000|套
8|Sealing 涂胶|胶枪密封组套|SG2 双组份|950|套
9|Vision 视觉|滚边视觉系统|VH2 双相机 轮廓检测|72000|套
9|Vision 视觉|取件引导系统|VP2 平面2D|55600|套
9|Vision 视觉|涂胶检测系统|VG3 胶宽胶高在线检测|83500|套
9|Vision 视觉|在线测量（新增）|VM4 四相机 车身尺寸|168000|套
9|3D scanning|3D扫描服务|SV3 单件扫描|3300|件
"""


def products(catalog):
    for line in catalog.strip().splitlines():
        family, category, name, spec, price, unit = line.split("|")
        yield Product(int(family), category, name, spec, float(price), unit)


INQUIRY_PRODUCTS = tuple(products(_CATALOG))
PRODUCTS = INQUIRY_PRODUCTS + tuple(products(_HISTORY))
# 离线筛选的技术字段，格式同基础目录。末两列为虚构计价基数和单位。
# 规格有客户、工位或商务信息时只留技术参数。空缺规格补充演示值。
FREQUENT_PRODUCTS = tuple(products(Path(__file__).with_name("frequent.txt").read_text(encoding="utf-8")))
PREFIXES = ("星岳", "蓝川", "远辰", "峻禾", "岚序", "云沐")
VENDORS_PER_FAMILY = len(PREFIXES)
COMPANIES = tuple(f"{prefix}{family}（模拟）" for family in FAMILIES
                  for prefix in PREFIXES)
PROJECTS = ("AURORA", "FALCON", "ORION", "PHOENIX", "ATLAS", "NOVA")
