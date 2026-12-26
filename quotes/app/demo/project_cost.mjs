import {installAdvanced} from './scenario.mjs';
// 原表及行号由路演样表的内容校验锁定。仅成本计算规则来自 V13，项目范围和工价为演示假设。
// 每个向量依次对应 CN01、CN02、EN01、EN02，不包含原始客户数据或正式库价格。
const layouts = {
  CN01: {index:0, totals:[['分项设备清单','J17']], controls:['J14','J15'], robot:'G9', scale:10000, color:'#173954'},
  CN02: {index:1, totals:[['工位报价','I19']], controls:[], color:'#174F45'},
  EN01: {index:2, totals:[['Cost Breakdown','J18']], controls:[], robot:'I11', color:'#373558'},
  EN02: {index:3, totals:[['Main line','I11'],['Support area','I11']], controls:['I8','I9','I10'], color:'#723A25'},
};
const cash='#,##0.00;(#,##0.00);0.00';
const pct='0.00%;(0.00%);0.00%';
const count='#,##0';
const pale='#E9F0F5', line='#CEDCE4', muted='#496073', white='#FFFFFF';
const range=(s,a)=>s.getRange(a);
function put(s,a,x) {
  const r=range(s,a);
  if(typeof x==='string' && x.startsWith('=')){
    r.formulas=[[x]];
    r.format.font.color=x.includes('!')?'#126343':'#162F42';
  } else if(x!=null) r.values=[[x]];
  return r;
}
function input(s,a,v,fmt=cash) {
  const r=put(s,a,v);
  r.format.fill='#FFF1CB';
  r.format.font.color='#174FA1';
  r.format.horizontalAlignment='right';
  r.setNumberFormat(fmt);
}
function band(s,n,last,text,bg,color,sz=10) {
  const r=range(s,'B'+n+':'+last+n);
  r.merge();
  put(s,'B'+n,text);
  if(bg)r.format.fill=bg;
  r.format.font={name:'Helvetica Neue',color,size:sz,bold:true};
  r.format.horizontalAlignment='left';
  r.format.rowHeight=sz===14?32:23;
}
function head(s,n,last,cols,color) {
  const r=range(s,'B'+n+':'+last+n);
  r.values=[cols];
  r.format.fill=color;
  r.format.font={name:'Helvetica Neue',size:10,bold:true,color:white};
  r.format.borders={insideVertical:{style:'thin',color:white}};
  r.format.horizontalAlignment='center';
  r.format.rowHeight=25;
}
function init(s,widths,end,title,ink){
  const last=String.fromCharCode(65+widths.length);
  const r=range(s,'B2:'+last+end);
  s.showGridLines=false;
  r.format.font={name:'Helvetica Neue',size:10,color:'#233F51'};
  r.format.verticalAlignment='center';
  r.format.rowHeight=22;
  range(s,'A1').format.columnWidth=2;
  range(s,'A1').format.rowHeight=7;
  widths.forEach((w,i)=>{s.getCell(1,i+1).format.columnWidthPx=w;});
  for(let n=4;n<=end;n+=2)range(s,'B'+n+':'+last+n).format.fill='#F5F8FB';
  band(s,2,last,s.name==='Basis'?title:title+'    '+s.name,null,ink,14);
  range(s,'B2:'+last+'2').format.borders={bottom:{style:'thin',color:ink}};
  if(s.name==='Basis')band(s,3,last,s.name,pale,ink);
}
function total(s,n,last,ink){
  const r=range(s,'B'+n+':'+last+n);
  r.format.fill=pale;
  r.format.font={name:'Helvetica Neue',size:10,bold:true,color:ink};
  r.format.borders={top:{style:'thin',color:line}};
  r.format.rowHeight=25;
}
function numeric(s,addr,fmt=cash){
  const r=range(s,addr);
  r.setNumberFormat(fmt);
  r.format.horizontalAlignment='right';
}
const ref=(tab,addr)=>"'" + tab + "'!" + addr;
const formula=(s,a,expr)=>put(s,a,'='+expr);
const gate=(ok,expr)=>'IF('+ok+','+expr+',"")';

export function addCostSheets(book,{project,materials,masked,items}){
  const cfg=layouts[project];
  if(!cfg)throw Error('Unknown demo layout');
  const en=project.startsWith('EN'), pos=cfg.index, ink=cfg.color;
  const t=(cn,eng)=>en?eng:cn, at=(...v)=>v[pos];
  const sc=book.worksheets.add('Total Cost');
  const m=book.worksheets.add('Manpower');
  const b=book.worksheets.add('Basis');
  const title=project+'    '+t('国内交付    模拟估算    人民币未税','Overseas delivery    Simulated estimate    CNY excl. VAT')+(masked?'    Masked':'');
  const main=cfg.totals[0][0], support=cfg.totals.at(-1)[0];
  init(b,[220,121,104,135,150,408],57,title,ink);
  numeric(b,'D6:D55',count);
  numeric(b,'E6:F55');
  range(b,'G6:G55').format.font.color=muted;
  const note=(n,cn,eng)=>put(b,'G'+n,t(cn,eng));
  head(b,5,'G',t(['原表拆分','来源','元换算倍数','', '金额（元）','取数说明'],['Equipment split','Source','CNY scale','','Cost (CNY)','Basis']),ink);
  put(b,'B6',t('原清单设备合计','Original equipment'));
  put(b,'C6',t('设备页','RFQ'));
  put(b,'D6',cfg.scale||1).setNumberFormat('#,##0');
  const refs=cfg.totals.map(([name,cell])=>ref(name,cell)).join(',');
  formula(b,'F6',gate('COUNT('+refs+')='+cfg.totals.length,'SUM('+refs+')*D6'));
  note(6,cfg.scale?'原表为万元，统一转换成人民币元。':'按原表设备合计取数。',cfg.totals.length>1?'Main line and support area combined.':'Equipment total on the original sheet.');
  put(b,'B7',t('其中已列电气物料','Controls already listed'));
  formula(b,'F7',gate('COUNT(F6)=1',cfg.controls.length?'SUM('+cfg.controls.map(a=>ref(support,a)).join(',')+')*D6':'0'));
  note(7,at('焊接控制箱、安全光幕，转入电气材料。','无单列电控件，成套产品按整机计价。','',''),pos===2?'Inspection and vision priced as complete units.':'Safety curtains, displays and proximity switches.');
  put(b,'B8',t('机械及成套设备净额','Mechanical packages'));
  formula(b,'F8',gate('COUNT(F6:F7)=2','F6-F7'));
  note(8,'已扣除上行，避免重复计价。','Excludes the controls shown above.');
  total(b,8,'G',ink);
  const qtyHeads=t(['配套电气物料','型号','假设数量','单价（元）','金额（元）','模拟报价索引及范围'],['Additional controls','Model','Assumed qty','Unit cost','Cost (CNY)','Demo reference and scope']);
  head(b,10,'G',qtyHeads,ink);
  const details={};
  const detail=(n,name,unit,qty,price,memo)=>{
    details[n]=name+' · '+unit;
    put(b,'B'+n,name);put(b,'C'+n,unit);
    for(const [col,value,fmt] of [['D',qty,count],['E',price,cash]]){
      if(typeof value==='string')put(b,col+n,value);
      else input(b,col+n,value,fmt);
    }
    formula(b,'F'+n,gate('AND(COUNT(D'+n+':E'+n+')=2,MIN(D'+n+':E'+n+')>=0)','D'+n+'*E'+n));
    put(b,'G'+n,memo);
  };
  const item=(n,model,name,qty,scope)=>{
    const x=materials[model];
    detail(n,name,model,qty,x?.price,(x?.ref||t('缺价','Missing'))+'    '+scope);
  };
  item(11,'PLC32',t('PLC 控制柜','PLC cabinet'),at(2,1,1,2),t('32 点，每个控制区一台。','32 I/O points per controller.'));
  item(12,'CB15',t('屏蔽电机电缆','Shielded motor cable'),at(12,6,8,10),t('每根 15 m，不含机械臂自带管线。','15 m per cable, excluding robot dress packs.'));
  item(13,'RC210',t('机器人控制柜','Robot controller'),cfg.robot?'='+ref(main,cfg.robot):0,t('仅为新增本体配柜，利旧设备不计。','One per new arm. Existing controllers are reused.'));
  item(14,'SC16',t('产线监控软件授权','Line monitoring licence'),1,t('每条线一套，覆盖 16 个工位。','One licence for up to 16 stations.'));
  put(b,'B15',t('电气物料合计','Total controls material'));
  formula(b,'F15',gate('COUNT(F7,F11:F14)=5','SUM(F7,F11:F14)'));
  note(15,'含已列电气物料及新增配套。','Includes existing and additional controls.');
  total(b,15,'G',ink);
  head(b,16,'G',t(['其他直接成本','单位','假设数量','模拟单价','金额（元）','估算依据'],['Other direct costs','Unit','Assumed qty','Unit cost','Cost (CNY)','Estimating basis']),ink);
  item(17,'LG8',t('木箱包装与国内运输','Crating and road freight'),at(3,2,2,2),t('按 8 吨整车估算。','8-tonne truckloads to port.'));
  detail(18,t('海外段运输','Ocean freight'),'40GP',at(0,0,2,2),en?15800:0,t('国内交付不计海外段。','Assumed sea freight per container.'));
  detail(19,t('现场测量','Site measurement'),t('天','day'),at(3,2,2,3),en?6500:4200,t('测量设备及操作员。','Equipment and operator.'));
  detail(20,t('叉车及吊装','Lifting equipment'),t('天','day'),at(6,4,5,6),en?3200:1450,t('含司机，归入机械安装调试。','Includes operator, charged to mechanical installation.'));
  detail(21,t('安装辅材','Consumables'),t('批','lot'),1,at(12000,6800,9700,8400),t('紧固件、标识与低值耗材。','Fasteners, labels and expendables.'));
  detail(22,t('认证','Certification'),t('项','lot'),en?1:0,en?18000:0,t('本案例未单列。','Simulated compliance review.'));
  detail(23,t('备件','Spare parts'),t('包','pack'),1,at(18000,9500,14000,7500),t('额外易损件包。','Additional wear parts.'));
  detail(24,t('财务费用','Financing'),t('项','lot'),1,at(9600,4600,11500,7600),t('按项目暂估融资费用。','Provisional financing allowance.'));
  detail(25,t('投标费用','Bid preparation'),t('项','lot'),1,at(8000,4800,9000,6500),t('投标准备一次性费用。','One-time bid preparation.'));
  detail(26,t('定制加工','Fabrication'),t('批','lot'),1,at(48000,35000,27000,31000),t('仅含新增转接件、支架。','New adapters and brackets only.'));
  for (const [n,cn,eng] of [[27,'安装总包','Installation contract'],[28,'设备总包','Turnkey equipment'],[29,'当地另购','Local purchases']]){
    detail(n,t(cn,eng),t('项','lot'),0,0,t('未另行发包。','No separate contract assumed.'));
  }
  put(b,'B30',t('其中包装费','Packing within LG8'));
  put(b,'C30','LG8');
  input(b,'D30',0.60,pct);
  formula(b,'F30',gate('AND(COUNT(F17,D30)=2,D30>=0,D30<=1)','F17*D30'));
  note(30,'假设包装占 60%，仅包装计入海外税费基数。','Assumed 60% packing share. Freight excluded from tax.');
  band(b,31,'G',t('海外差旅摊销','Overseas travel per work hour'),pale,ink);
  head(b,32,'G',t(['差旅项','周期','分摊工时','单人费用','每小时费用','分摊依据'],['Travel item','Period','Hours','Cost / person','Cost / hour','Allocation']),ink);
  for(const [n,label,period,hours,rate] of [[33,'Hotel','day',8,680],[34,'Flights','month',240,7800],[35,'Transport','quarter',720,4200],[36,'Per diem','day',8,280]]){
    put(b,'B'+n,t(['住宿','机票','交通','补贴'][n-33],label));
    put(b,'C'+n,t(['天','月','季度','天'][n-33],period));
    put(b,'D'+n,hours).setNumberFormat('#,##0');
    input(b,'E'+n,en?rate:0);
    formula(b,'F'+n,gate('AND(COUNT(E'+n+')=1,E'+n+'>=0)','E'+n+'/D'+n));
    note(n,'国内项目不计海外差旅。','V13 uses 8 hours/day and 30 days/month.');
  }
  put(b,'B37',t('海外差旅费率','Travel premium'));
  formula(b,'F37',gate('COUNT(F33:F36)=4','SUM(F33:F36)'));
  note(37,'国内工时采用本地费率。','Applied to overseas staff hours only.');
  total(b,37,'G',ink);
  put(b,'B38',t('国内现场补贴','Domestic site allowance'));
  input(b,'D38',70);
  note(38,'元/小时。已含补贴的工种仅增加海外差额。','Only the excess travel cost applies if already paid.');
  put(b,'B39',t('海外陪产模拟工价','Standby vendor rates'));
  put(b,'C39',t('元/小时','CNY / h'));
  [150,300,300].forEach((v,i)=>input(b,'DEF'[i]+'39',en?v:0));
  note(39,'依次为机械安装、机器人编程、电气调试。','Mechanical install, robot programming, controls tests.');
  head(b,40,'G',t(['定价参数','参考表','费率','', '', '计费基数'],['Pricing input','V13 source','Rate','','','Calculation base']),ink);
  const rates=[
    ['质保准备金','Warranty','E47',0.0025,'项目总成本','Total project cost'],
    ['质量费用','Quality','E48',0.002,'项目总成本','Total project cost'],
    ['通胀','Inflation','D20',0.01,'通胀前直接成本，含质保和质量费','Direct costs including warranty and quality'],
    ['风险准备金','Contingency','E22',0.01,'按含风险金额倒算','Grossed up before overhead'],
    ['间接费用','Overhead','D23',0.0149,'含风险准备金的成本','Cost including contingency'],
    ['目标毛利率','Gross margin','FCA D31',0.13,'报价 = 总成本 ÷ (1 − 毛利率)','Selling price = total cost / (1 − margin)']
  ];
  rates.forEach(([cn,eng,src,rate,base,baseEn],i)=>{
    const n=i+41;
    put(b,'B'+n,t(cn,eng));put(b,'C'+n,src);
    input(b,'D'+n,rate,pct);
    note(n,base,baseEn);
  });
  put(b,'B48',t('海外税费估算毛利参数','Duty gross-up margin'));
  put(b,'C48','Tax H2');input(b,'D48',0.15,pct);
  note(48,'仅用于海外税费，不影响报价毛利率。','Only for duty estimates, separate from sales margin.');
  head(b,49,'G',t(['海外项目税费','计费基数','不退税率','关税率','费用（元）','V13 模拟口径'],['Overseas charges','Basis (CNY)','Non-refund.','Duty rate','Charge (CNY)','V13 scenario only']),ink);
  const base="'Total Cost'!";
  const taxable=[['物料及包装','Materials and packing',"SUM('Total Cost'!D4:D6,'Total Cost'!D10,'Total Cost'!D14,'Total Cost'!D17,F30)",0.023],
    ['国内服务','Services in China',0,0.06],
    ['海外自有服务','Own services abroad','SUM(Manpower!F18:F23,Manpower!F26,Manpower!F29,Manpower!F32,Manpower!F34,Manpower!F37,Manpower!F40,Manpower!F42,Manpower!F46,Manpower!F50,Manpower!F52:F53)',0],
    ['国内供应商海外服务','China supplier abroad',0,0],['当地分包','Local subcontractor',0,0]];
  for(const [i,[cn,eng,v,rate]] of taxable.entries()){
    const n=i+50;
    put(b,'B'+n,t(cn,eng));
    if(!en)put(b,'C'+n,0);
    else if(typeof v==='string')formula(b,'C'+n,v);
    else input(b,'C'+n,0);
    input(b,'D'+n,rate,pct);input(b,'E'+n,0,pct);
    formula(b,'F'+n,gate('AND(COUNT(C'+n+':E'+n+',D48)=4,MIN(C'+n+':E'+n+')>=0,D48>=0,D48<1)',en?'C'+n+'*SUM(D'+n+':E'+n+')/(1-$D$48)':'0'));
    note(n,'国内交付，税费关闭。',i===0?'Packing only from LG8. Excludes all freight.':'No separate charge assumed.');
  }
  numeric(b,'C50:C54');
  put(b,'B55',t('海外税费合计','Total overseas charges'));
  formula(b,'F55',gate('COUNT(F50:F54)=5','SUM(F50:F54)'));
  total(b,55,'G',ink);
  band(b,57,'G',t('黄色为可调整输入。工时、费率及补充物料均为模拟估算，Q 编号指向模拟库。','Yellow cells are editable. Hours, labour rates and additional scope are simulated. Q numbers refer to demo quotes.'),pale,ink);

  // 工时与工价均为模拟。行号与 V13 的 Total Manpower 对齐，费率按自制及外购工时加权。
  init(m,[121,265,126,112,135,99,99,96,104],57,title,ink);
  head(m,3,'J',t(['工作包','工种','模拟工时','综合工价','人工费（元）','自制工价','外购工价','自制占比','差旅/小时'],
    ['Workstream','Activity','Hours','Hourly rate','Cost (CNY)','In-house','Vendor','Make %','Travel / h']),ink);
  numeric(m,'D4:D46','#,##0');numeric(m,'E4:H55');numeric(m,'I4:I46',pct);numeric(m,'J4:J46');
  const crew=[
    ['机械设计','Mechanical design',[160,128,112,104],210,105,1],
    ['仿真与离线编程','Simulation and OLP',[264,48,152,160],210,130,1],
    ['机械虚拟调试','Mechanical VC',[40,16,32,24],210,175,1],
    ['布局与工艺支持','Layout and process support',[56,48,56,40],210,0,1],
    ['标准化支持','Standards support',[8,8,12,8],340,0,1],
    ['电气硬件设计','Controls hardware design',[120,80,96,104],230,135,.3],
    ['软件设计','Controls software design',[144,88,128,120],230,135,.3],
    ['电气虚拟调试','Controls VC',[160,100,100,160],230,170,.3],
    ['机械安装','Mechanical installation',[280,184,200,224],0,55,0],
    ['机械调试','Mechanical commissioning',[144,104,128,112],195,55,0],
    ['机器人编程','Robot programming',[96,24,48,64],'=G39',160,0],
    ['电气安装','Electrical installation',[184,120,156,152],0,65,0],
    ['电气支持','Electrical support',[48,32,40,40],'=G10+Basis!D38',170,.2],
    ['电气调试','Controls commissioning',[96,56,80,80],'=G10+Basis!D38',170,.2],
    ['机械安装','Mechanical installation',[240,152,176,208],0,55,0],
    ['机械调试','Mechanical commissioning',[168,120,156,144],'=G13',55,0],
    ['机器人编程','Robot programming',[288,80,96,144],'=G14',160,0],
    ['电气安装','Electrical installation',[168,112,144,136],0,65,0],
    ['电气支持','Electrical support',[64,40,64,48],'=G16',170,.2],
    ['电气调试','Controls commissioning',[144,96,144,128],'=G17',170,.2],
    ['机械负责人（厂内）','Mechanical lead, plant',[48,32,40,36],360,0,1],
    ['国内机械支持','Mechanical support, China',[32,24,0,0],'=G6+Basis!D38',0,1],
    ['海外机械支持','Mechanical support, abroad',[0,0,64,48],'=G5',0,1],
    ['厂内项目经理','Project manager, plant',[96,72,96,80],390,0,1],
    ['国内现场项目经理','Project manager, China',[40,32,0,0],'=G27+Basis!D38',0,1],
    ['海外现场项目经理','Project manager, abroad',[0,0,48,40],'=G27',0,1],
    ['厂内施工经理','Site manager, plant',[48,40,48,40],260,0,1],
    ['国内施工经理','Site manager, China',[104,64,0,0],'=G30+Basis!D38',0,1],
    ['海外施工经理','Site manager, abroad',[0,0,104,88],'=G30',0,1],
    ['国内安全管理','EHS, China',[32,24,0,0],150,0,1],
    ['海外安全管理','EHS, abroad',[0,0,40,32],'=G33+Basis!D38',0,1],
    ['电气负责人（厂内）','Controls lead, plant',[48,32,40,36],325,0,1],
    ['国内电气负责人','Controls lead, China',[32,24,0,0],'=(G35+Basis!D38)*0.3+(G23+J23)*0.7',0,1],
    ['海外电气负责人','Controls lead, abroad',[0,0,48,40],'=G35',0,1],
    ['机器人负责人（厂内）','Robotics lead, plant',[32,12,24,20],260,0,1],
    ['国内机器人负责人','Robotics lead, China',[24,12,0,0],'=G38+Basis!D38',0,1],
    ['海外机器人负责人','Robotics lead, abroad',[0,0,32,24],'=G38',0,1],
    ['国内供应链协调','Supply coordination, China',[20,16,0,0],285,0,1],
    ['海外供应链协调','Supply coordination, abroad',[0,0,32,24],'=G41+Basis!D38',0,1]
  ];
  for(const [i,[cn,eng]] of crew.entries()){
    const n=i+4;
    const stage=n<9?t('机械设计','Mechanical'):n<12?t('电气设计','Controls'):n<18?t('厂内','Plant'):n<24?t('客户现场','Customer'):t('项目管理','Management');
    put(m,'B'+n,stage);
    put(m,'C'+n,t(cn,eng));
    // Plan and Resources supply the applied hours and rates. Only the source cells are editable.
    formula(m,'F'+n,gate('AND(COUNT(D'+n+':E'+n+')=2,MIN(D'+n+':E'+n+')>=0)','D'+n+'*E'+n));
    if([4,9,12,18,24].includes(n))range(m,'B'+n+':J'+n).format.borders={top:{style:'thin',color:'#96B0C1'}};
  }
  const other=[
    ['培训','Training',at(16,16,24,16),'=AVERAGE(E25,E39,E36)'],
    ['包装与运输','Packing and freight',null,null,'=SUM(Basis!F17:F18)'],
    ['国内陪产','Standby in China',at(48,24,0,0),'=AVERAGE(H23,H20,H18)'],
    ['海外陪产','Standby abroad',at(0,0,48,40),'=IF(COUNT(Basis!D39:F39)=3,AVERAGE(Basis!D39:F39),"")'],
    ['质保准备金','Warranty',null,'=Basis!D41'],
    ['质量费用','Quality',null,'=Basis!D42'],
    ['国内测量','Measurement in China',null,null,en?'=0':'=Basis!F19'],
    ['海外测量','Measurement abroad',null,null,en?'=Basis!F19':'=0'],
    ['国内吊装','Lifting in China',null,null,en?'=0':'=Basis!F20'],
    ['海外吊装','Lifting abroad',null,null,en?'=Basis!F20':'=0'],
    ['安装辅材','Consumables',null,null,'=Basis!F21'],
    ['认证','Certification',null,null,'=Basis!F22'],
    ['额外场地租金','Workshop rent',null,null,0]
  ];
  for(const [i,[cn,eng,h,rate,value]] of other.entries()){
    const n=43+i;
    put(m,'B'+n,n>=49&&n<=52?t('转机械安装','To mech.'):t('其他','Other'));
    put(m,'C'+n,t(cn,eng));
    if(h===null && rate)put(m,'E'+n,rate);
    if(n===55)input(m,'F'+n,value);
    else if(value!=null)put(m,'F'+n,value);
    else formula(m,'F'+n,gate('AND(COUNT(D'+n+':E'+n+')=2,MIN(D'+n+':E'+n+')>=0)','D'+n+'*E'+n));
  }
  range(m,'B43:J43').format.borders={top:{style:'thin',color:'#96B0C1'}};
  for (const n of [47,48]){
    numeric(m,'D'+n);numeric(m,'E'+n,pct);
    const r=range(m,'G'+n+':J'+n);r.merge();
    put(m,'G'+n,t('基数为项目总成本（元），不计工时。','Based on total cost in CNY, not hours.'));
  }
  // T = ((P + (w+q)T)(1+i)+tax)(1+o)/(1-c). 代数反解，避免 D47 与 D24 循环。
  formula(m,'D47',gate("COUNT('Total Cost'!D36)=1","'Total Cost'!D36"));
  formula(m,'D48',gate('COUNT(D47)=1','D47'));
  put(m,'B56',t('人工小计','Labour'));
  put(m,'C56',t('含管理、培训与陪产','Incl. management and standby'));
  for(const c of ['D','F']){
    const cells=c+'4:'+c+'43,'+c+'45:'+c+'46';
    formula(m,c+56,gate('COUNT('+cells+')=42','SUM('+cells+')'));
  }
  numeric(m,'D56','#,##0.00');numeric(m,'F56');total(m,56,'J',ink);
  band(m,57,'J',t('模拟工时与工价可编辑。综合工价 =（自制工价 + 差旅）× 自制占比 + 外购工价 × 外购占比。','Simulated labour. Blended rate = (in-house rate + travel) × make share + vendor rate × buy share.'),pale,ink);

  init(sc,[132,270,163,108,449],50,title,ink);
  head(sc,3,'F',t(['类别','项目成本构成','人民币（元）','占总成本','计算依据及范围'],['Group','Project cost breakdown','Cost (CNY)','Share','Basis and scope']),ink);
  numeric(sc,'D4:D44');numeric(sc,'E4:E27',pct);
  const costRows=[
   ['国内采购及成套设备','Purchased equipment','Basis!F8','原表采购总额减去已列电气材料。','Original total less embedded controls.'],
   ['当地采购','Local procurement','Basis!F29','仅含当地另购件。','Additional local procurement only.'],
   ['加工制造','Fabrication','Basis!F26','额外支架和连接件，模拟暂估。','Extra brackets and adapters.'],
   ['机械设计与仿真','Mechanical engineering','SUM(Manpower!F4:F8)','机械设计、仿真、工艺与标准化。','Design, simulation, process support and standards.'],
   ['机械安装调试及测量吊装','Mechanical installation and tests','SUM(Manpower!F12:F13,Manpower!F18:F19,Manpower!F49:F52)','含测量与吊装，已从其他费用中剔除。','Includes measurement and lifting once.'],
   ['机器人编程','Robot programming','SUM(Manpower!F14,Manpower!F20)','厂内和客户现场。','Plant and customer site.'],
   ['电气材料','Controls material','Basis!F15','原表电气件加补充柜体、线缆及软件。','Existing controls plus cabinets, cables and software.'],
   ['电气设计及虚拟调试','Controls design and VC','SUM(Manpower!F9:F11)','硬件、软件和虚拟调试。','Hardware, software and virtual commissioning.'],
   ['电气安装与现场调试','Electrical installation and tests','SUM(Manpower!F15:F17,Manpower!F21:F23)','安装、电气支持、调试。','Installation, support and commissioning.'],
   ['机电安装总包','Turnkey installation','Basis!F27','本次按分项计价。','No turnkey installation assumed.'],
   ['设备总包','Turnkey packages','Basis!F28','本次按分项计价。','No turnkey packages assumed.'],
   ['项目管理','Project management','SUM(Manpower!F24:F42)','含专业负责人、项目管理、现场及安全支持。','Includes team leads, managers, EHS and coordination.'],
   ['其他项目费用','General items','SUM(Manpower!F43:F48,Manpower!F53:F55)','含质保、质量、培训、包装运输、陪产、辅材及认证。','Warranty, quality, training, logistics, standby and supplies.'],
   ['备件','Spare parts','Basis!F23','模拟备件包，单独计列。','Additional spare parts.'],
   ['财务费用','Financing','Basis!F24','模拟融资成本。','Assumed financing cost.'],
   ['投标费用','Bid preparation','Basis!F25','模拟投标准备费。','Estimated bid cost.'],
   ['通货膨胀','Inflation','SUM(D4:D19)*Basis!D43','以上成本 × 通胀率。','Direct cost multiplied by inflation rate.'],
   ['海外税费','Overseas charges','Basis!F55','国内项目关闭，不含增值税。','V13 Tax estimate. Excludes sales VAT.'],
   ['风险准备金','Contingency','SUM(D4:D21)/(1-Basis!D44)*Basis!D44','风险前小计 ÷（1 − 风险率）× 风险率。','Gross-up using the contingency rate.'],
   ['间接费用','Overhead','SUM(D4:D22)*Basis!D45','含风险准备金的小计 × 间接费率。','Overhead on cost including contingency.']
  ];
  for(const [i,[cn,eng,expr,desc,english]] of costRows.entries()){
    const n=i+4;
    const group=n<=9?t('机械','Mechanical'):n<=12?t('电气','Controls'):n<=14?t('总包','Turnkey'):n===15?t('管理','Management'):n<20?t('其他','Other'):t('附加成本','Allowances');
    put(sc,'B'+n,group);put(sc,'C'+n,t(cn,eng));put(sc,'F'+n,t(desc,english));
    const valid=n<=15||n===17||n===18||n===19?'D33=1':'COUNT(D36)=1';
    formula(sc,'D'+n,gate(valid,expr));
    formula(sc,'E'+n,gate('AND(COUNT(D24)=1,D24>0)','D'+n+'/$D$24'));
    if([10,13,15,16,20].includes(n))range(sc,'B'+n+':F'+n).format.borders={top:{style:'thin',color:'#96B0C1'}};
  }
  const out=(n,cn,eng,expr,hint,desc)=>{
    put(sc,'C'+n,t(cn,eng));formula(sc,'D'+n,expr);put(sc,'F'+n,t(hint,desc));
  };
  put(sc,'B24',t('总成本','Cost'));
  out(24,'项目总成本','Total project cost',gate('COUNT(D4:D23)=20','SUM(D4:D23)'),'不含增值税，已含质保与质量费用。','Excludes VAT. Includes warranty and quality.');
  formula(sc,'E24',gate('COUNT(D24)=1','SUM(E4:E23)'));total(sc,24,'F',ink);
  out(25,'电气成本小计','Controls total',gate('COUNT(D24)=1','SUM(D10:D13)'),'电气材料、设计和安装调试，已计入总成本。','Material, design and installation. Already in cost.');
  out(26,'其中人工费','Labour including management',gate('COUNT(D24)=1','Manpower!F56'),'含电气人工，不能与上行相加。','Includes controls labour. Do not add to the row above.');
  out(27,'其中质保准备金','Warranty',gate('COUNT(D24)=1','Manpower!F47'),'已计入其他项目费用。','Already included in general items.');
  out(28,'其中质量费用','Quality',gate('COUNT(D24)=1','Manpower!F48'),'已计入其他项目费用。','Already included in general items.');
  for(const n of [25,26,27,28])formula(sc,'E'+n,gate('AND(COUNT(D24)=1,D24>0)','D'+n+'/$D$24'));
  numeric(sc,'E28',pct);
  out(29,'目标毛利率','Target gross margin','Basis!D46','按销售额计提。','Share of selling price.');
  numeric(sc,'D29',pct);
  out(30,'预计毛利','Estimated gross profit',gate('COUNT(D31)=1','D31-D24'),'未税报价减项目总成本。','Price less project cost.');
  out(31,'项目未税报价','Selling price excl. VAT',gate('COUNT(D24)=1','D24/(1-D29)'),'总成本 ÷（1 − 毛利率）。','Cost divided by (1 − margin).');
  put(sc,'B31',t('项目总价','Price'));
  const priceRow=range(sc,'B31:F31');priceRow.format.fill=ink;priceRow.format.rowHeight=30;
  priceRow.format.font={name:'Helvetica Neue',size:11,bold:true,color:white};
  band(sc,32,'F',t('计算与核对','Calculation checks'),pale,ink);
  // 只检查上游独立输入，不引用由质保或报价回写的行。
  const complete='AND(COUNT(Basis!F6:F8,Basis!F11:F14,Basis!F17:F30,Basis!F37,Manpower!F55:F56)=24,Manpower!F55>=0,COUNT(Basis!D38,Basis!D39:F39)=4,MIN(Basis!D38,Basis!D39:F39)>=0,COUNT(Basis!D41:D46)=6,MIN(Basis!D41:D46)>=0,MAX(Basis!D41:D46)<1,Basis!F6>0)';
  out(33,'基础输入完整','Input readiness','IF('+complete+',1,0)','1 表示完整。缺少设备价或必填参数时不出总价。','1 = ready. Incomplete inputs suppress the quote.');
  numeric(sc,'D33','0');
  out(34,'扣除质保和质量费的直接成本','Direct cost before reserves',gate('D33=1','SUM(D4:D15,D17:D19,Manpower!F43:F46,Manpower!F53:F55)'),'未计通胀、税费、风险及间接费。','Excludes inflation, duties, contingency and overhead.');
  out(35,'质保与质量费反算系数','Reserve denominator',gate('D33=1','1-Basis!D44-SUM(Basis!D41:D42)*(1+Basis!D43)*(1+Basis!D45)'),'反算总成本，避免循环引用。','Solves for the cost base without a circular link.');
  numeric(sc,'D35','0.00000000');
  out(36,'质保及质量费用基数','Warranty and quality base',gate('AND(COUNT(D34:D35,Basis!F55)=3,D35>0)','(D34*(1+Basis!D43)+Basis!F55)*(1+Basis!D45)/D35'),'对应 V13 人工表 D47 的项目总成本。','V13 manpower D47 uses total project cost.');
  out(37,'总成本与反算基数差额','Cost reconciliation',gate('COUNT(D24,D36)=2','ROUND(D24-D36,2)'),'预期差额为零。','Expected difference is zero.');
  out(38,'原设备拆分差额','Equipment reconciliation',gate('COUNT(D24)=1','ROUND(D4+D10-SUM(Basis!F11:F14)-Basis!F6,2)'),'原表电气物料仅计一次，预期差额为零。','Original controls are counted once. Expected zero.');
  out(39,'毛利校验差额','Margin reconciliation',gate('COUNT(D31)=1','ROUND(D30-D31*D29,2)'),'预期差额为零。','Expected difference is zero.');
  range(sc,'D37:D39').conditionalFormats.addCustom('=ABS(D37)>0.005',{fill:'#FCE5E5',font:{color:'#9E2222',bold:true}});
  band(sc,41,'F',t('取价依据与估算范围','Estimate scope and price basis'),pale,ink);
  const notes=[
    ['原清单沿用模拟库人民币未税单价，优先取成交价，同档取最近一笔。新增配套见 Basis，工时与模拟工价见 Manpower。','Original and added items use demo CNY quotes, with concluded prices preferred and newest first within each group.'],
    ['按 V13 的 Total Cost 汇总，毛利率按 China&IC FCA。设计、安装及管理按模拟工时和工价估算。','V13 Total Cost structure with the FCA margin. Manpower hours, labour rates, quantities and overseas charges are simulated.'],
    ['黄色为可调整的模拟输入。第 25 至 28 行仅作分析，不重复计入总成本。','Edit yellow inputs on Basis and Manpower. Rows 25 to 28 are included above and may overlap.']
  ];
  notes.forEach(([cn,eng],i)=>band(sc,42+i,'F',t(cn,eng),null,muted));
  band(sc,46,'F',t('V13 成本占比对照','V13 cost ratios'),pale,ink);
  numeric(sc,'D47:D50',pct);
  const ratio=(n,cn,eng,expr,c,e)=>out(n,cn,eng,gate('AND(COUNT(D24)=1,D24>0)',expr),c,e);
  ratio(47,'电气占比','Controls share','E25','V13 D25，含机电安装总包。','V13 D25 includes turnkey installation.');
  ratio(48,'采购及材料占比','Purchasing and material share','SUM(E4:E6,E10,E14,E17)','V13 D26，含加工、设备总包与备件。','V13 D26 includes fabrication, packages and spares.');
  ratio(49,'V13 人工占比（广义）','V13 manpower share','1-D48','V13 D27，包括物流、风险及间接费等。','V13 D27 includes freight, contingency and overhead.');
  ratio(50,'按工时计算的人工占比','Labour by hours','E26','仅含工时乘工价所得的人工费。','Labour hours multiplied by blended hourly rates.');
  // 保留原表合计和所有单元格定位。项目价格按工作簿整体范围显示，仅放在首页。
  const orig=book.worksheets.getItem(main);
  const amount=cfg.totals[0][1][0], from=Number(cfg.totals[0][1].slice(1));
  const prior=String.fromCharCode(amount.charCodeAt(0)-1),last=String.fromCharCode(amount.charCodeAt(0)+1);
  for(const [i,[cn,eng,source]] of [['项目总成本','Whole project cost',24],['项目未税报价','Whole project price excl. VAT',31]].entries()){
    const row=from+2+i;
    const label=range(orig,'B'+row+':'+prior+row);label.merge();
    put(orig,'B'+row,t(cn+(cfg.scale?'（万元）':'（元）')+'    详见 Total Cost',eng+' (CNY)    See Total Cost'));
    const value=range(orig,amount+row+':'+last+row);value.merge();
    const addr=base+'D'+source;
    formula(orig,amount+row,gate('COUNT('+addr+')=1',cfg.scale?addr+'/Basis!D6':addr));
    value.setNumberFormat(cfg.scale?'#,##0.000000':cash);value.format.horizontalAlignment='right';
    const bar=range(orig,'B'+row+':'+last+row);
    bar.format.fill=i===1?ink:pale;bar.format.rowHeight=26;
    bar.format.verticalAlignment='center';bar.format.font={name:'Helvetica Neue',size:10,bold:true,color:i===1?white:ink};
  }

  // 由同一张表提供网页计算依赖、输入白名单和导出结果。
  const jobs = crew.map(([name],i)=>({name,row:i+4}));
  for(const n of [43,45,46])jobs.push({name:other[n-43][0],row:n});
  const read=(sheet,a)=>range(sheet,a).values[0][0];
  const amountAt=n=>read(sc,'D'+n);
  const scenario=installAdvanced({book,sc,m,b,crew,other,jobs,project,en,ink,t,init,head,band,total,numeric,
    put,input,formula,gate,read,details,items,cfg,taxable});
  const sameCents=(n,cents)=>Number.isFinite(amountAt(n)) && Math.round(amountAt(n)*100)===cents;
  return {
    apply({hours,basis_points,advanced={}}) {
      if(hours.length!==jobs.length || basis_points.length!==rates.length)throw Error('Invalid parameter count');
      scenario.apply(advanced,hours);
      basis_points.forEach((bp,i)=>put(b,'D'+(41+i),bp/10000));
    },
    agrees({cost_cents,price_cents,fca_cents}) {
      const fca=book.worksheets.getItem('FCA');
      if (fca_cents && !['G32','J32'].every((a,i)=>Number.isFinite(read(fca,a)) &&
        Math.round(read(fca,a)*100)===fca_cents[i]))return false;
      return sameCents(24,cost_cents) && sameCents(31,price_cents)
        && [37,38,39].every(n=>amountAt(n)===0);
    },
    snapshot() {
      if(!Number.isFinite(amountAt(31)))return {ready:false};
      return {
        ready:true, project, masked, advanced:scenario.data(), equipment:read(b,'F6'), controls:read(b,'F7'),
        cost:amountAt(24), price:amountAt(31), reserves:amountAt(27)+amountAt(28),
        lines:costRows.map(([name],i)=>({name,row:i+4,value:amountAt(i+4)})),
        jobs:jobs.map(({name,row})=>({name,row,hours:read(m,'D'+row),rate:read(m,'E'+row)})),
        rates:rates.map(([name],i)=>({name,bp:Math.round(read(b,'D'+(41+i))*10000)}))
      };
    }
  };
}
