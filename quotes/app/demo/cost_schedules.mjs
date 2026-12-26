// V13 specialty estimates. Enabled rows replace the corresponding manual allowance;
// they are never added to that allowance. The demo uses fictional unit prices.
export function engineering(c){
  const {t,sheet,ink,head,put,column,out,panel,control,total,sub,name,cfg}=c;
  const e=sheet('Engineering',[231,104,108,110,118,116,110,105,110,108,122],66,'仿真、虚拟调试与检测','Simulation, VC & measuring');
  const z=sheet('Tooling',[262,116,106,116,112,105,99,140,124],50,'工装材料与设计','Tooling & design');
  const tools=control(z,'C3','工装材料及设计','替代加工制造和机械设计工时');
  put(z,'B3',t('使用测算 1/0','Use estimate 1/0'));
  const types=['固定支撑','定位夹紧','单杆伸缩销','双导杆伸缩销','勾销缸','固定销','接近开关','光电开关','吸盘及连接件','真空发生器','CCS 摆动','KS 缸摆动','导轨滑移','手动翻转','手动旋转','BASE 1㎡','BASE 1.3㎡','BASE 8㎡','底部夹具','滚边胎膜','双面框架','四面框架','4m × 2m 框架','型材抓手 小','型材抓手 中','型材抓手 大','型材抓手 特大','焊接抓手 小','焊接抓手 大','Parking','固定支架','机器人底座','搬运小车','精度料车','精度料库','夹紧定位器差价','其他定位器差价','气动件','阀岛底价','阀岛'];
  const typeEN=['Support','Locating clamp','Pin, single rod','Pin, double rod','Hook cylinder','Fixed pin','Proximity switch','Photo switch','Suction kit','Vacuum generator','CCS swing','KS swing','Slide','Manual flip','Manual rotation','Base 1 m²','Base 1.3 m²','Base 8 m²','Bottom fixture','Hemming die','Frame 2 sides','Frame 4 sides','4 m × 2 m frame','Profile gripper S','Profile gripper M','Profile gripper L','Profile gripper XL','Weld gripper S','Weld gripper L','Parking','Fixed support','Robot base','Trolley','Precision cart','Precision rack','Clamp delta','Locator delta','Pneumatics','Valve base','Valve island'];
  const tool=panel('engineering','工装材料与设计',['单价','设计小时','实物数','设计数','同类套数','设计系数','成本','工时'],
    '按部件汇总各工装的数量与需设计数量。材料成本按同类套数放大，设计工时只计需设计部分。价格为模拟值。',tools,['Tooling!I46','Tooling!J46']);
  head(z,5,'J',t(['工装部件','单价','设计小时','实物数','设计数','套数','设计系数','成本','设计工时'],
    ['Component','CNY','Hours','Qty','Design qty','Sets','Factor','Cost','Design h']),ink);
  types.forEach((label,i)=>{
    const n=i+6, q=[6,8,4,2,0,4,4,2,0,0,0,0,1][i]||0;
    put(z,'B'+n,t(label,typeEN[i]));
    const ds=[650,1480,980,1400,1100,380,260,360,280,460,5100,5300,8900][i]||800+250*(i%9);
    const ins=[ds,[6,8,4,4,3,2,1,2][i]||3,q,q,1,1];
    tool(label,...ins.map((v,k)=>column(z,'CDEFGH'[k]+n,'number',v)),
      out(z,'I'+n,'C'+n+'*E'+n+'*G'+n),out(z,'J'+n,'D'+n+'*F'+n+'*H'+n));
  });
  put(z,'B46',t('工装合计','Tooling total'));
  out(z,'I46','SUM(I6:I45)');out(z,'J46','SUM(J6:J45)'); total(z,46,'J',ink);
  sub(z,48,'J',t('材料按数量和套数计，设计按设计数和系数计。只列额外加工范围。','Include additional scope only. Design hours use design quantity and factor.'));
  const start=(n,title,eng,target)=>{
    put(e,'B'+n,t(title,eng));
    put(e,'D'+n,t('计入 1/0','Use 1/0'));
    return control(e,'C'+n,title,target);
  };
  const sim=start(3,'仿真与离线编程','Simulation & OLP','替代仿真与离线编程工时');
  const simPanel=panel('engineering','仿真与离线编程',['非对称','对称','减工艺','加工艺','有增减','不变','仿真 h','OLP h','总工时'],
    '前六列填各类机器人数量。底部可调车型、节拍、主机厂、滚边等系数以及 PD、点云和人机分析工时。',sim,['Engineering!K33']);
  head(e,5,'K',t(['工艺 / 数量','非对称','对称','减工艺','加工艺','有增减','不变','仿真 h','OLP h','总工时'],
    ['Application','Asym.','Sym.','Remove','Add','Both','Same','Sim h','OLP h','Hours']),ink);
  const scenario=['搬运','自动胶枪','定位焊','补焊','抓手及补焊','抓手补焊涂胶','抓手固定涂胶','激光焊','弧焊','螺柱焊','滚边'];
  const simEng=['Handling','Gluing','Geo weld','Respot','Gripper & respot','Gripper, weld, glue','Gripper & glue','Laser','Arc','Stud','Hemming'];
  put(e,'B6',t('工艺系数','Process factor'));
  simPanel('工艺系数',...[1,.5,.4,.5,.8,.1].map((v,i)=>column(e,'CDEFGH'[i]+6,'coefficient',v)));
  const factorNames=['车型','节拍','主机厂','滚边车型','滚边节拍','滚边区域'];
  const enNames=['Models','JPH','OEM','Hemming models','Hemming JPH','Hemming zone'];
  scenario.forEach((label,i)=>{
    const n=i+7;put(e,'B'+n,t(label,simEng[i]));
    const args=[i===0?1:0,i===1?1:0,0,0,0,0,[60,60,80,50,70,80,76,60,50,60,200][i],[32,16,32,16,32,32,20,16,16,16,48][i]];
    simPanel(label,...args.map((x,k)=>column(e,'CDEFGHIJ'[k]+n,'number',x)),
      out(e,'K'+n,'('+[...'CDEFGH'].map(v=>v+n+'*'+v+'6').join('+')+')*(I'+n+'+J'+n+')*E19*'+(i===10?'F19*G19*H19':'C19*D19')));
  });
  head(e,18,'H',[t('修正系数','Factors'),...t(factorNames,enNames)],ink);
  simPanel('车型 / 节拍 / 主机厂 / 滚边车型、节拍、区域',...[...'CDEFGH'].map(x=>column(e,x+'19','coefficient',1)));
  head(e,20,'K',t(['补充工作','数量','工时 / 项','','','','','','','总工时'],['Other work','Qty','Hours ea','','','','','','','Hours']),ink);
  const extra=panel('engineering','PD、点云与人机分析',['数量','工时 / 项','折算工时'],'汇入仿真与离线编程。');
  ['PD 单工位','PD 区域','PD 多区域','搭建结构库','点云单工位','点云区域','点云多区域','CA1 / CA2','定位夹具','补焊及涂胶','上件口'].forEach((label,i)=>{
    const n=21+i;
    put(e,'B'+n,t(label,['PD station','PD area','PD multi','Library','Cloud station','Cloud area','Cloud multi','CA1 / CA2','Fixture','Respot & seal','Load port'][i]));
    extra(label,column(e,'C'+n,'count',i===7?1:0),column(e,'D'+n,'number',[400,600,800,4,120,160,260,8,12,6,6][i]),out(e,'K'+n,'C'+n+'*D'+n+'*E19'+(i>=7?'*C19*D19':'')));
  });
  put(e,'B33',t('仿真总工时','Simulation h'));out(e,'K33','SUM(K7:K17,K21:K31)');total(e,33,'K',ink);
  const vc=start(35,'机械虚拟调试','Mechanical VC','替代机械虚拟调试工时');
  const vcPanel=panel('engineering','虚拟调试 VC',['正常数','对称数','单项工时','总工时'],'按正常 PLC 和对称 PLC 的数量折算。',vc,['Engineering!F45']);
  head(e,36,'F',t(['PLC 类别','正常数','对称数','单项工时','总工时'],['PLC type','Standard','Symmetric','Hours ea','Hours']),ink);
  put(e,'B37',t('对称系数','Symmetry factor'));
  vcPanel('对称系数',null,column(e,'D37','coefficient',.7));
  ['≥8 GEO','≥8 RESPOT','4–7 GEO','4–7 RESPOT','≤3 robots','Finish','Buffer'].forEach((label,i)=>{
    const n=i+38;put(e,'B'+n,label);
    vcPanel(label,column(e,'C'+n,'count',i===4?1:0),column(e,'D'+n,'count',0),
      column(e,'E'+n,'number',[200,160,160,130,100,80,80][i]),out(e,'F'+n,'(C'+n+'+D'+n+'*D37)*E'+n));
  });
  put(e,'B45',t('虚拟调试工时','VC hours'));out(e,'F45','SUM(F38:F44)');total(e,45,'F',ink);
  const measure=start(47,'现场检测','Measuring','替代现场测量暂估或租赁测量费用');
  const measurePanel=panel('engineering','检测与精度安装',['数量','工时 / 件','总工时'],'按总工时除以每天工时向上取整。使用检测测算时替代租赁中的测量部分。',measure,['Engineering!E61']);
  head(e,48,'E',t(['项目','数量','工时 / 件','总工时'],['Item','Qty','Hours ea','Hours']),ink);
  ['夹具','定位抓手','APC','台车 / Pallet','滚床','Opengate','机器人精度安装','往复杆'].forEach((label,i)=>{
    const n=i+49;put(e,'B'+n,t(label,['Fixtures','Grippers','APC','Pallet','Rollers','Opengate','Precision install','Reciprocator'][i]));
    measurePanel(label,column(e,'C'+n,'count',i===0?5:0),column(e,'D'+n,'number',[2,2,1,1,2,6,.3,16][i]),out(e,'E'+n,'C'+n+'*D'+n));
  });
  for(const [i,cn,eng,val] of [[58,'小时 / 天','Hours / day',7],[59,'检测日价','CNY / day',4100]]){
    put(e,'B'+i,t(cn,eng));measurePanel(cn,column(e,'C'+i,'positive',val));
  }
  put(e,'B60',t('检测天数','Days'));out(e,'E60','ROUNDUP(SUM(E49:E56)/C58,0)');
  put(e,'B61',t('检测费用','Measuring cost'));out(e,'E61','E60*C59');total(e,61,'E',ink);
  const robot=robots(c);
  return {tool:{switch:tools,cost:'Tooling!I46',result:'Tooling!J46'},sim:{switch:sim,result:'Engineering!K33'},
    vc:{switch:vc,result:'Engineering!F45'},measure:{switch:measure,result:'Engineering!E61'},robot};
}

function robots({t,sheet,ink,head,put,column,out,panel,control,total,sub}){
  const r=sheet('Robots',[230,115,110,110,115,115,125,124,120],41,'机器人编程工时','Robot programming');
  put(r,'B3',t('计入 1/0','Use 1/0'));
  const sw=control(r,'C3','机器人编程','替代厂内和现场机器人编程工时');
  put(r,'B4',t('直接现场 1/0','Direct onsite 1/0'));
  const mode=panel('engineering','机器人编程 · 方案',['参数'],'勾选直接现场时采用第二组工时，另一个方案仅对照。系数相乘后乘各工序工时及台数。',sw,['Robots!H39','Robots!I39']);
  mode('采用直接现场方案',column(r,'C4','flag',0));
  const names=['搬运','焊接','搬运焊接复合','涂胶','SPR','螺柱焊','激光','滚边','弧焊','其他 1','其他 2','其他 3'];
  const apps=['Handling','Welding','Combined','Sealing','SPR','Stud','Laser','Roll hemming','Arc welding','Other 1','Other 2','Other 3'];
  for(const j of [0,1]){
    const b=6+j*16;
    const tip=j?'直接现场':'厂内加现场';
    const p=panel('engineering','机器人编程 · '+tip,['数量','预装 h','厂内 h','现场安装 h','现场调试 h','厂内合计','现场合计','总工时'],'适用系数可按项目类型、车型、数量、节拍、调试周期、VC 和客户调整。');
    head(r,b,'I',[t(tip,j?'Direct onsite':'Plant + site'),...t(['类型','车型','数量','节拍','周期','VC','客户'],['Type','Model','Count','JPH','Duration','VC','OEM'])],ink);
    p('类型 / 车型 / 数量 / 节拍 / 周期 / VC / 客户',...[...'CDEFGHI'].map((a,k)=>column(r,a+(b+1),'coefficient',k===2?1.15:1)));
    head(r,b+2,'J',t(['应用','台数','预装','厂内','现场安装','现场调试','厂内合计','现场合计','总工时'],['Application','Qty','Pre','Plant','Site install','Commission','Plant h','Site h','Hours']),ink);
    names.forEach((cn,i)=>{
      const n=b+3+i;
      put(r,'B'+n,t(cn,apps[i]));
      const hours=([[2.4,2.4,7.2,7.2],[3.6,3.6,9.6,12],[4.8,4.8,12,14.4],[2.4,3.6,7.2,7.2],[4.8,4.8,12,9.6],[2.4,3.6,7.2,9.6],[2.4,4.8,7.2,14.4],[2.4,4.8,7.2,14.4],[2.4,4.8,7.2,12]][i]||[0,0,0,0]);
      if(j)hours[1]=0;
      const factor=[...'CDEFGHI'].map(k=>k+(b+1)).join('*')+'*C'+n;
      p(cn,...[i===0?2:0,...hours].map((v,k)=>column(r,'CDEFG'[k]+n,'number',v)),
        out(r,'H'+n,'(D'+n+'+E'+n+')*'+factor),out(r,'I'+n,'(F'+n+'+G'+n+')*'+factor),out(r,'J'+n,'H'+n+'+I'+n));
    });
    put(r,'B'+(b+15),t('方案工时','Scenario h'));
    for(const k of 'HIJ')out(r,k+(b+15),'SUM('+k+(b+3)+':'+k+(b+14)+')');
    total(r,b+15,'J',ink);
  }
  put(r,'B39',t('选用方案工时','Selected hours'));
  for(const k of 'HIJ')out(r,k+'39','IF(C4=1,'+k+'37,'+k+'21)');
  total(r,39,'J',ink);
  return {switch:sw,result:'Robots!H39',site:'Robots!I39'};
}

export function packing({sheet,t,head,ink,put,panel,control,column,out,total,en}){
  const p=sheet('Packing',[235,132,148,138,158],19,'包装与运费','Packing and freight');
  put(p,'B3',t('采用包装测算 1/0','Use estimate 1/0'));
  const sw=control(p,'C3','包装运输','替代 LG8 和海运暂估，税基只含包装');
  const top=panel('delivery','包装运输 · 路线',['参数'],'国内按 17.5 米车，海外按 40GP 柜。路线费率为模拟值，按实际城市可修改。',sw,['Packing!C13','Packing!C15','Packing!C16']);
  const settings=[
    [4,'海外运输','Overseas',+en,'flag'],[5,'大连发运（关闭为上海）','Dalian (off = Shanghai)',0,'flag'],
    [6,'额外电气车 / 柜数','Extra loads',1,'count'],[7,'上海运费 / 车','Shanghai / truck',6800,'price'],
    [8,'大连运费 / 车','Dalian / truck',8200,'price'],[9,'海运费 / 柜','Ocean / container',15800,'price'],[10,'港杂及内陆费 / 批','Port & inland',8000,'price']];
  settings.forEach(([n,cn,eng,v,kind])=>{put(p,'B'+n,t(cn,eng));top(cn,column(p,'C'+n,kind,v));});
  const boxes=panel('delivery','包装运输 · 箱体及装载量',['件数','件 / 车','件 / 柜','长 m','宽 m','高 m','余量 m','底板 / ㎡','侧板 / ㎡','辅料 / m³','每件包装','车柜数','包装合计'],'按实际尺寸和余量计算木箱材料。车柜数先汇总再向上取整。');
  const label=t(['品类','件数','件 / 车','件 / 柜','长','宽','高','余量','底板','侧板','辅料','包装 / 件','车柜','包装合计'],
    ['Type','Qty','Per truck','Per box','L','W','H','Margin','Floor','Wall','Fill','Unit pack','Loads','Total packing']);
  const cn=['夹具','抓手','工作台','双面框架','四面框架','支架','停车架','机器人底座','料架'];
  const eng=['Fixture','Gripper','Station','Frame 2','Frame 4','Stand','Parking','Robot base','Cart'];
  const normal=[[29,20,1,1,1.5],[16,10,2,1,1.5],[8,5,2,2,1.5],[5,3.5,3,2,1.5],[4,2.5,4,2,1.5]];
  const variants=[normal,[[56,30,1,.5,.8],[29,20,1,1,1],[16,10,2,1,1],[8,5,2,2,1],[8,2.5,4,2,1]],normal,
    [normal[1],normal[4]],[[2,.75,4,4,1.5],[1.5,.33,6,6,1.5]],[[56,30,1,.5,1],[56,30,1,.5,2],[20,12,1,.5,3]],
    [[29,20,1,1,1],[16,10,2,1,1],[8,5,2,2,1]],[[20,14,1.3,1.3,1]],normal];
  // Numeric details use a separate tab to avoid overlapping the freight summary.
  const s=sheet('Crates',[170,...Array(10).fill(90),112,90,120],36,'箱体用料与装载','Crate dimensions and loading');
  head(s,3,'O',label,ink);
  let n=4;
  variants.forEach((group,i)=>group.forEach((dims,j)=>{
    const tag=' · '+(group.length===5?['XS','S','M','L','XL'][j]:j+1);
    put(s,'B'+n,t(cn[i],eng[i])+tag);
    const inputs=[n===5?8:n===11?4:0,...dims,.2,...(en?[114,40,33]:[102,34,17])];
    const l='(F'+n+'+I'+n+')',w='(G'+n+'+I'+n+')',h='(H'+n+'+I'+n+'/2)';
    const expr=l+'*'+w+'*J'+n+'+('+l+'*'+w+'+2*('+l+'+'+w+')*'+h+')*K'+n+'+'+l+'*'+w+'*'+h+'*L'+n;
    boxes(cn[i]+tag,...inputs.map((v,k)=>column(s,'CDEFGHIJKL'[k]+n,k>=1&&k<=5?'positive':'number',v)),
      out(s,'M'+n,expr),out(s,'N'+n,'C'+n+'/IF(Packing!C4=1,E'+n+',D'+n+')'),out(s,'O'+n,'M'+n+'*C'+n));
    n++;
  }));
  for(const [i,cn1,eng1,expr] of [[12,'机械运输数','Mechanical loads','ROUNDUP(SUM(Crates!N4:N34),0)'],
    [13,'合计车 / 柜','Total loads','C12+C6'],[14,'运输费','Freight','C13*IF(C4=1,C9,IF(C5=1,C8,C7))+IF(C4=1,C10,0)'],
    [15,'包装费','Packing','SUM(Crates!O4:O34)'],[16,'合计','Total','C14+C15']]){
    put(p,'B'+i,t(cn1,eng1));out(p,'C'+i,expr);
  }
  total(p,16,'F',ink);
  return {switch:sw,pack:'Packing!C15',amount:'Packing!C16'};
}

export function commercial({sheet,t,head,ink,put,panel,column,out,total,sub,gate,pct}){
  const f=sheet('FCA',[243,112,132,113,105,132,113,105,132,113],52,'FCA 分项折扣与投标','FCA estimates & bids');
  const pricing=panel('fca','商务假设',['参数'],'预估价和投标价分别从原始分项金额独立计算。两个毛利率独立于主报价。欧元和含税金额仅供参考。');
  const assumptions=[[3,'欧元兑人民币','CNY per EUR',7.694,'fx'],[4,'参考增值税率 %','VAT for reference',.13,'share'],[5,'机器人台数','Robots',1,'positive'],[6,'PLC 数量','PLCs',1,'positive']];
  for(const [n,cn,eng,v,k] of assumptions){
    put(f,'B'+n,t(cn,eng));pricing(cn,column(f,'C'+n,k,v));
  }
  put(f,'B8',t('成本保留系数 100% 表示不调整。','100% retains the full cost.'));
  head(f,9,'K',t(['分项','编号','基准成本','欧元','预估系数','预估成本','欧元','投标系数','投标成本','欧元'],
     ['Component','#','Base CNY','EUR','Estimate %','Estimate','EUR','Bid %','Bid','EUR']),ink);
  const line=panel('fca','FCA 分项系数',['基准成本','预估系数 %','预估成本','投标系数 %','投标成本'],'按 V13 的 H、O 列分别乘基准成本。系数为 90% 即保留 90%。机会与风险偏差仅用于 FCA。');
  const groups=[
    ['加工制造','Machining','T6',90,85],['机械及成套设备','Mechanical','T4+T5+T14',87,85],
    ['电气材料','Controls material','T10',90,89],
    ['电气人工','Controls labour','SUM(M9:F11,M15:F17,M21:F23,M35:F37)',90,89],
    ['机器人人工','Robotics','SUM(M14,M20,M38:F40)',80,65],['机械设计','Mechanical design','SUM(M4:F8,M24)',80,65],
    ['机械安装','Mechanical install','M12+M18',80,70],['机械调试及工程支持','Mech. commissioning','SUM(M13,M19,M25:F26,M30:F34,M51:F52)',75,70],
    ['管理、测量、培训、陪产','PM & services','SUM(M27:F29,M41:F43,M45:F46,M49:F50)',50,65],
    ['安装总包','Turnkey install','T13',100,100],['备件、租金、包装及其他','Logistics & other','SUM(T17,M44,M53:F55)',100,100],
    ['财务费用','Finance','T18',90,75],['投标费用','Bidding','T19',90,75],
    ['机会与风险偏差','Deviation','SUM(F39:F49)',100,100],null,
    ['间接费、质保和质量','OH, warranty, quality','T23+M47+M48',100,100],
    ['通胀','Inflation','T20',100,100],['风险','Risk','T22',100,100],['税费','Duties','T21',100,100]];
  const ready="COUNT('Total Cost'!D24)=1";
  groups.forEach((g,i)=>{
    if(!g)return;
    const [cn,eng,expr,best,bid]=g,n=i+10;
    put(f,'B'+n,t(cn,eng));put(f,'C'+n,n-9);
    const formula=expr.replace(/\bT(\d+)/g,"'Total Cost'!D$1").replace(/\bM(\d+)/g,'Manpower!F$1');
    line(cn,out(f,'D'+n,gate(ready,formula)),
      column(f,'F'+n,'factor',best/100),out(f,'G'+n,gate(ready,'D'+n+'*F'+n)),
      column(f,'I'+n,'factor',bid/100),out(f,'J'+n,gate(ready,'D'+n+'*I'+n)));
  });
  for(const [n,cn,eng] of [[24,'直接成本小计','Subtotal'],[29,'未税成本合计','Total cost'],[31,'毛利率','Gross margin'],[32,'未税报价','Excl. VAT'],[33,'含税参考','Incl. VAT']])put(f,'B'+n,t(cn,eng));
  out(f,'D31',"'Total Cost'!D29",pct);
  pricing('预估毛利率 %',column(f,'G31','rate',.13));
  pricing('投标毛利率 %',column(f,'J31','rate',.13));
  for(const [k,z] of [['D','E'],['G','H'],['J','K']]){
    out(f,k+24,gate(ready,'SUM('+k+'10:'+k+'23)'));
    out(f,k+29,gate(ready,'SUM('+k+'24:'+k+'28)'));
    out(f,k+32,gate('AND('+ready+','+k+'31<1)',k+'29/(1-'+k+'31)'));
    out(f,k+33,gate(ready,k+'32*(1+C4)'));
    for(const n of [...Array.from({length:20},(_,i)=>i+10),32,33])out(f,z+n,gate('AND('+ready+',C3>0)',k+n+'/C3'));
  }
  for(const n of [24,29,32])total(f,n,'K',ink);
  for(const [n,cn,eng,expr] of [[34,'单台机器人编程','Programming per robot',"T9/C5"],[35,'单 PLC 电气成本','Controls per PLC','SUM(T10:D12)/C6'],[36,'单 PLC 人工','Labour per PLC','SUM(T11:D12)/C6']]){
    put(f,'B'+n,t(cn,eng));pricing(cn,out(f,'D'+n,gate(ready,expr.replace(/T(\d+)/g,"'Total Cost'!D$1"))));
  }
  sub(f,37,'K',t('偏差仅用于 FCA。正差额增加成本，负差额减少成本。','FCA only. Positive deviations increase costs.'));
  head(f,38,'F',t(['机会与风险','当前成本','目标成本','计入 1/0','偏差'],['Opportunity or risk','Now','Target','Use 1/0','Deviation']),ink);
  const risk=panel('fca','机会与风险偏差',['当前成本','目标成本','采用','偏差'],'仅计入 FCA 的预估和投标，保持主报价独立。');
  for(let n=39;n<=49;n++){
    put(f,'B'+n,t('机会 / 风险 ','Risk / opportunity ')+(n-38));
    risk('偏差 '+(n-38),column(f,'C'+n,'number',0),column(f,'D'+n,'number',0),
      column(f,'E'+n,'flag',0),out(f,'F'+n,'(D'+n+'-C'+n+')*E'+n));
  }
  pricing('预估目标价 / 元',column(f,'C51','number',0));
  pricing('目标毛利率 %',column(f,'C52','rate',.13));
  put(f,'B51',t('目标报价','Target price'));put(f,'B52',t('目标毛利率','Target margin'));
  put(f,'F51',t('成本上限','Cost cap'));pricing('目标成本上限',out(f,'G51','C51*(1-C52)'));
}
