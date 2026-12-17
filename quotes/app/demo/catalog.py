"""虚构的汽车制造设备目录。品类沿用系统词表，规格及基价独立编制。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    family: int
    category: str
    name: str
    spec: str
    price: int
    unit: str


# 每个专业方向对应八家虚构供方。第一个规格为常规配置，另有升级包。
FAMILIES = ("运动", "输送", "机器人", "铆接", "焊装", "电气", "夹具", "工程", "工艺", "检测")
_CATALOG = """
0|7-Axis|七轴设备（地轨）|AX6 行程6000mm 负载1000kg|105000|套
0|AGV|潜伏式 AGV|AGV12 载重1200kg|159000|台
0|Shuttle/Turntable 转台|双工位转台|RT2 直径3200mm|83400|套
0|Hoist 吊具|白车身吊具|HT8 额定800kg|46500|套
0|Air Chuck|气动卡盘|CH6 六爪 160mm|6800|件
0|NC Locator|数控定位器|NL3 三轴 400mm|28000|套
0|NC|数控滑台|NC5 行程500mm|35200|套
0|Windmill|四面旋转夹具|WM4 伺服定位|137000|套
1|Roller bed 滚床|升降滚床|RB5 长5000mm 载重1500kg|56800|套
1|Roller bed_Power bed|动力滚床|PB4 长4000mm|38200|套
1|Roller conveyor|积放辊道输送机|RC3 3000mm|22200|段
1|APC Conveyor|板链输送机|APC8 双链 8m|73200|段
1|EMS|空中悬挂输送小车|EMS6 600kg|48000|台
1|MFG_Skid Pallet|车身滑橇|SK5 5000mm|12400|套
1|Small pallet|电池托盘|PL2 2200mm|7400|个
1|MFG_料箱|周转料箱|BX1 1200mm|1200|个
1|Framing|侧围合拼输送机构|FR2 双侧定位|142000|套
2|Robot 机器人|工业机器人本体|RB210 210kg 臂展2700mm|228000|台
2|Robot 机器人|机器人本体含安装调试|RB210 210kg 臂展2700mm|258000|套
2|Robot 机器人|机器人控制柜|RC210 400V|35600|台
2|MFG_机器人底座|机器人底座|BS8 高800mm|7200|套
2|Cobot|协作机器人本体|CO12 12kg 臂展1300mm|93600|台
2|Dressing 管线包|机器人管线包|DR6 六轴耐磨|13800|套
2|Tool Changer 换枪盘|自动换枪盘|TC2 额定200kg|24600|套
2|TCP|机器人TCP标定装置|TCP3 三点校准|15400|套
2|Spare Parts 备件维保|机器人备件包|SP6 轴承及密封件|2900|套
3|Rivet|气动铆接枪|RV40 40kN|54600|把
3|SPR|自冲铆钉枪|SPR8 喉深800mm|128500|套
3|FSPR 自冲铆接|自冲铆接系统|FS50 50kN|186000|套
3|FDS 自流钻|自流钻拧紧系统|FD6 M6|139000|套
3|RSR SPRP 一体铆焊|一体铆焊工作站|RS2 伺服送铆|226000|套
3|Clinch|无铆钉压铆机|CL8 80kN|72500|台
3|Feeder|自动送钉机|FE6 M6|18600|台
3|Punch|气液冲孔单元|PU8 直径8mm|36800|套
3|Rivet|电动拉铆枪|BR6 6mm|9900|把
4|Welding Gun 焊枪|伺服焊枪|WG6 C型 600mm|64200|把
4|Arc Welding|弧焊电源|AW5 500A|47800|台
4|Tip Dresser 修磨器|电极帽修磨器|TD2 双面|12100|套
4|Stud|螺柱焊枪|SW8 M8|25400|把
4|Nut welding|螺母焊机|NW8 M8|87600|台
4|Arplas|薄板电阻点焊系统|AP3 三层板|131000|套
4|Timer|中频焊接控制器|WT1 1000Hz|32800|台
4|REW 摩擦焊|摩擦焊接单元|RE4 4mm|146000|套
4|RESW 塞钉焊|塞钉焊设备|RS6 6mm|158000|套
5|Cable 线缆|伺服电机电缆|CB15 15m 屏蔽|1260|根
5|Control|PLC 控制柜|PLC32 32点|33400|台
5|Safety|安全光栅|SL1 保护高1200mm|4380|套
5|Monitor|工位监视屏|MP24 24寸|3350|台
5|Roller door|快速卷帘门|RD3 3000mm|18800|套
5|Fence|安全围栏|FN2 高2000mm|620|米
5|RIP/HIP 单元|水气单元|WH4 四路 带流量监控|9300|套
5|Software|产线监控软件授权|SC16 16工位|27000|套
6|Pneumatic_Clamp|气动夹紧器|PC40 缸径40mm|1750|个
6|Pneumatic_Power Clamp|强力夹紧器|PCL63 缸径63mm|2360|个
6|Pneumatic_Pneumatic|气动阀岛|VI16 16位|3800|组
6|Zero-point 零点定位|零点定位模块|ZP20 锁紧力20kN|5850|套
6|MFG_TOS抓手|车门抓手|GR2 双工位|31500|套
6|MFG_八角管|轻量化八角管|OC60 60mm|680|米
6|Floating unit|柔性浮动单元|FU5 补偿5mm|6500|个
6|Carbon fiber|碳纤维横梁|CF2 长2000mm|12200|根
6|Pressing Tabletop|气动压装平台|PT5 50kN|39200|套
7|Commercial 商务费用|机器人现场调试服务费|RB210 标准班次8h|2600|人天
7|Service|机器人离线编程服务|RB210 轨迹优化|2200|人天
7|Installation|机器人现场安装|RB210 地脚固定|4300|台
7|Logistics|木箱包装及运输费|LG8 8吨整车|6500|车
7|3rd Party Certification|第三方安全认证|CE2 双工位|38000|项
7|Steel structure|钢结构平台|SS5 高5000mm|13200|吨
7|Room 房体|隔音防护房体|RM4 4m隔间|76500|套
7|Exhaust 除尘|焊烟除尘系统|EX6 6000m3/h|78600|套
7|Commercial 商务费用|机器人维保服务费|RB210 年度点检|5300|台
7|Commercial 商务费用|机器人操作培训费|RB210 现场教学|2400|人天
8|Sealing 涂胶|涂胶设备|SL55 55加仑 双泵|132000|套
8|Sealing 涂胶|涂胶系统|SL5 5加仑 单泵|72600|套
8|Tooling 工具刀具|硬质合金钻头|DT8 直径8mm|285|支
8|Tightening 拧紧工具|电动拧紧轴|TT80 80Nm|22400|套
8|Deburring|去毛刺单元|DB6 6000rpm|53500|套
8|Grinding|浮动打磨头|GD2 2kW|17500|台
8|Hemming 滚边|柔性滚边头|HM3 三轮|69200|套
8|Lubrication|集中润滑系统|LB8 八路|6800|套
8|Cutting|切割工作台|CT3 长3000mm|46000|台
9|Laser 激光|光纤激光器|LS6 6kW|335000|台
9|Vision 视觉|视觉系统（定位引导）|VS3 双目3D|89000|套
9|Sensor|接近传感器|SN18 M18|185|只
9|Gauge 检具|车门总成检具|GA2 双基准|42000|套
9|3D scanning|三维扫描仪|SC4 精度0.04mm|179000|台
9|Marking 打码|激光打码机|MK20 20W|32500|台
9|PE Stamp|气动打刻机|PS12 12位|15800|台
9|Ultrasonic|超声波测厚仪|UT5 5MHz|13500|台
9|其他|工位防错指示灯|PK4 四色|380|套
"""


def products():
    for line in _CATALOG.strip().splitlines():
        family, category, name, spec, price, unit = line.split("|")
        yield Product(int(family), category, name, spec, int(price), unit)


PRODUCTS = tuple(products())
COMPANIES = tuple(f"{prefix}{family}（模拟）" for family in FAMILIES
                  for prefix in ("星岳", "蓝川", "远辰", "峻禾", "岚序", "云沐", "青屿", "铭岑"))
PROJECTS = ("AURORA", "FALCON", "ORION", "PHOENIX", "ATLAS", "NOVA", "IRIS", "NEBULA",
            "LYRA", "VEGA", "POLAR", "LUNAR", "CEDAR", "MAPLE", "ZEPHYR", "HELIOS",
            "DELTA", "KEPLER", "COMET", "PULSAR", "RIVER", "CEDAR2", "MARS", "HAWK",
            "SATURN", "MISTRAL", "DUNE", "SOLAR", "CYGNUS", "QUARTZ")
