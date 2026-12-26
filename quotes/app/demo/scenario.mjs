// All formula sources are our own sealed demo layouts. The browser receives numbers and formulas,
// never a path, a macro-enabled source workbook or an unrestricted cell write API.
import {engineering, packing, commercial} from './cost_schedules.mjs';

const LETTER='ABCDEFGHIJKLMNOPQRSTUVWXYZ';
const cash='#,##0.00;(#,##0.00);0.00', pct='0.00%;(0.00%);0.00%';
const kinds={number:[0,1e8,1], price:[0,1e8,1], wan:[0,1e8,10000], count:[0,1e6,1],
  positive:[.01,1e8,1], share:[0,100,0.01], rate:[0,99.99,.01], factor:[0,1000,.01],
  flag:[0,1,1], fx:[.0001,10000,1], coefficient:[0,100,1]};
function snapshot(book) {
  const values={},formulas={};
  for(const sheet of book.worksheets.items) {
    const range=sheet.getUsedRange(), cells=range.values, expr=range.formulas;
    const r0=range.rowIndex,c0=range.columnIndex;
    for(let r=0;r<cells.length;r++) for(let c=0;c<cells[r].length;c++) {
      const key=sheet.name+'!'+LETTER[c+c0]+(r+r0+1), f=expr[r][c];
      if(typeof f==='string'&&f.startsWith('=')) formulas[key]=f;
      else if(Number.isFinite(cells[r][c]))values[key]=cells[r][c];
    }
  }
  return {values,formulas};
}
export function installAdvanced(ctx) {
  const {book,sc,m,b,crew,other,jobs,project,en,ink,t,init,head,band,total,numeric,put,input,formula,gate,read,details,items,cfg}=ctx;
  const fields={},tables=[],switches=[],tabs={},labels={};
  for(const s of book.worksheets.items)tabs[s.name]=s;
  const name=(s,a)=>s.name+'!'+a;
  function column(s,a,kind='number',value) {
    const key=name(s,a);
    fields[key]=kind;
    if(value!==undefined)input(s,a,value,['share','rate','factor'].includes(kind)?pct:kind==='flag'?'0':kind==='fx'?'0.0000':cash);
    return key;
  }
  function sheet(id,widths,n,cn,eng) {
    const s=book.worksheets.add(id);tabs[id]=s;
    init(s,widths,n,project+'    '+t(cn,eng)+'    '+t('模拟估算','Simulated'),ink);
    return s;
  }
  function panel(area,title,columns,help='',sw=null,result=null) {
    const p={area,title,columns,help,sw,result,rows:[]};
    tables.push(p);
    return (label,...cells)=>p.rows.push([label,...cells]);
  }
  const out=(s,a,expr,fmt=cash)=>{
    formula(s,a,expr);
    numeric(s,a,fmt);
    return name(s,a);
  };
  const sub=(s,n,last,title)=>band(s,n,last,title,'#E4EDF7',ink);
  const control=(s,a,title,target)=>{
    const key=column(s,a,'flag',0);
    switches.push({key,title,target});
    return key;
  };
  const shared={...ctx,sheet,panel,control,sub,column,out,name,labels,fields,LETTER,cash,pct};
  // Price / quantity controls always retain a separate record of the original quote.
  const source=sheet('Equipment',[270,96,114,128,103,123,135,139],17,'设备取价与试算对照','RFQ price changes · CNY');
  head(source,3,'I',t(['设备','报价索引','原数量','原价（元）','现数量','现价（元）','金额','差额'],
    ['Equipment','Quote ref.','Orig. qty','Orig. CNY','Qty','Price','Amount','Change']),ink);
  const equip=panel('material','原清单设备',['数量','单价 / 元','小计 / 元','调整差额'],
    '修改仅用于本次试算，保留模拟库原价和编号。CN01 自动换算为万元。');
  const originals=[];
  for(const [i,it] of items.entries()){
    const n=i+4, s=tabs[it.tab], originalPrice=read(s,it.price);
    const product=it.product;
    put(source,'B'+n,product);put(source,'C'+n,read(s,it.ref));
    put(source,'D'+n,it.qty);put(source,'E'+n,Number.isFinite(originalPrice)?Math.round(originalPrice*it.scale*100)/100:null);
    const orig=(a)=>"'"+it.tab+"'!"+a;
    out(source,'F'+n,orig(it.quantity));
    out(source,'G'+n,gate('COUNT('+orig(it.price)+')=1',orig(it.price)+'*'+it.scale));
    out(source,'H'+n,gate('COUNT(G'+n+')=1','ROUND(F'+n+'*G'+n+',2)'));
    out(source,'I'+n,gate('COUNT(H'+n+')=1','H'+n+'-D'+n+'*E'+n));
    equip(product,column(s,it.quantity,'positive'),column(s,it.price,it.scale>1?'wan':'price'),name(source,'H'+n),name(source,'I'+n));
    originals.push(it);
  }
  numeric(source,'D4:E13');
  sub(source,15,'I',t('金额统一用人民币元。历史报价与试算差额分开显示。','CNY. Original quotes remain visible alongside adjusted amounts.'));
  sub(source,16,'I',t('在原设备页修改数量和单价。差额 = 当前金额 − 原数量 × 原价。','Edit quantities and prices on the RFQ. Change = current amount less original amount.'));

  const detailPanel=(area,title,rows)=>{
    const add=panel(area,title,['数量','单价 / 元','小计 / 元'],rows.includes(13)?
      '机器人控制柜默认跟随本体数量。手动指定数量后采用指定值。':'独立测算启用后，以测算结果替换对应暂估项。');
    for(const n of rows){
      const label=details[n];
      add(label,column(b,'D'+n,'count'),column(b,'E'+n,'price'),name(b,'F'+n));
    }
  };
  detailPanel('material','配套电气物料',[11,12,13,14]);
  detailPanel('material','加工、备件及项目费用',[21,22,23,24,25,26,27,28,29]);
  detailPanel('delivery','包装、运输与现场服务',[17,18,19,20]);
  const single=panel('delivery','包装与场租',['输入']);
  single('包装占 LG8 比例 %',column(b,'D30','share'));
  single('场地租金 / 元',column(m,'F55'));
  const travel=panel('delivery','差旅与陪产',['金额 / 元','分摊工时','元 / 小时'],'按住宿、机票、交通、补贴分摊。已含现场补贴的工种只增加差额。');
  for(const [i,label] of ['住宿 / 天','机票 / 月','交通 / 季','补贴 / 天'].entries()){
    const n=33+i;
    travel(label,column(b,'E'+n),column(b,'D'+n,'positive'),name(b,'F'+n));
  }
  travel('国内现场补贴 / 小时',column(b,'D38'));
  for(const [i,label] of ['机械安装','机器人编程','电气调试'].entries()) travel('海外陪产 · '+label+' / 小时',column(b,LETTER[i+3]+'39'));

  const misc=sheet('Delivery',[220,128,125,132,135,132,150],34,'交付与现场成本','Delivery & site costs');
  head(misc,3,'H',t(['项目','参数','说明','','','',''],['Input','Value','Notes','','','','']),ink);
  const option=(n,label,eng,v,kind='flag')=>{
    put(misc,'B'+n,t(label,eng));
    if(kind==='flag')put(misc,'D'+n,t('1 启用，0 关闭','1 on, 0 off'));
    return column(misc,'C'+n,kind,v);
  };
  const delivery=panel('delivery','交付与海外税费',['输入'],'海外现场差旅与税费开关独立。切换开关不会更改已设的运费、工时或当地采购数量。');
  delivery('海外现场差旅',option(4,'海外现场差旅','Travel abroad',Number(en)));
  delivery('计入海外税费',option(5,'计入海外税费','Overseas charges',Number(en)));
  delivery('海外税费换算 Margin %',column(b,'D48','rate'));
  delivery('现场测量、吊装归海外',option(6,'测量吊装归海外','Site services abroad',Number(en)));
  delivery('外币兑人民币',option(7,'外币兑人民币','FX to CNY',7.2,'fx'));
  const tax=panel('delivery','税基和税率',['计费基数 / 元','不退税率 %','关税率 %','费用 / 元'],'物料及自有海外服务的基数自动汇总。其他类别可单独填入税基。');
  for(const [i,label] of ['物料与包装','国内服务','海外自有服务','国内供应商海外服务','当地分包'].entries()){
    const n=i+50;
    if(i===0||i===2)formula(b,'C'+n,ctx.taxable[i][2]);
    else column(b,'C'+n,'number',0);
    tax(label,name(b,'C'+n),column(b,'D'+n,'share'),column(b,'E'+n,'share'),name(b,'F'+n));
    formula(b,'F'+n,gate('AND(COUNT(C'+n+':E'+n+',D48)=4,MIN(C'+n+':E'+n+')>=0,D48>=0,D48<1)',
      'IF(Delivery!C5=1,C'+n+'*SUM(D'+n+':E'+n+')/(1-$D$48),0)'));
    put(b,'G'+n,t('税费开关见 Delivery C5。','Controlled by Delivery C5.'));
  }
  put(b,'G30',t('包装按可调比例拆出。运输费不进入税基。','Packing share only. Freight excluded from tax.'));
  put(b,'G37',t('海外现场开关见 Delivery C4。','Travel switch on Delivery C4.'));
  put(sc,'F21',t('按 Delivery 的税费开关计算，不含销售增值税。','Overseas charges switch on Delivery. Excludes VAT.'));
  const aux=engineering(shared);
  const shipping=packing(shared);
  const rentSwitch=control(misc,'C9','现场设备租赁','替代测量和吊装暂估，测量专项优先');
  put(misc,'B9',t('使用租赁明细 1/0','Use site details 1/0'));
  head(misc,10,'H',t(['租赁项目','单价（元）','数量','司机工时','外币时价','合计（元）','类别'],
    ['Rental','Rate CNY','Qty','Driver h','FX / h','Cost CNY','Type']),ink);
  const rent=panel('delivery','现场设备租赁',['单价 / 元','数量','司机工时','司机外币时价','合计 / 元'],
    '启用后按明细替代测量与吊装。海外叉车、吊车按四周计价，司机工时乘外币时价和汇率。',rentSwitch);
  const rentals=[
    ['国内激光跟踪仪 / 天','Tracker / day',4200,en?0:2],['国内测量负责人 / 小时','Measurement lead / h','=Manpower!E31',0],
    ['国内叉车 / 月','Forklift / month',6200,en?0:1],['国内吊车 / 天','Crane / day',1100,en?0:2],
    ['海外测量安装 / 小时','Overseas install / h',620,en?8:0],['海外测量 / 小时','Overseas measure / h',640,en?12:0],
    ['海外测量负责人 / 小时','Overseas lead / h','=Manpower!E32',0],
    ['海外小叉车','Small forklift',32900,en?1:0],['海外大叉车','Large forklift',36100,0],
    ['海外吊车','Crane',37000,0],['海外升降平台','Scissor lift',29400,0]];
  for(const [i,[cn,eng,v,q]] of rentals.entries()){
    const n=11+i;
    put(misc,'B'+n,t(cn,eng));
    if(typeof v==='string')put(misc,'C'+n,v);
    const a=column(misc,'C'+n,'price',typeof v==='string'?undefined:v),z=column(misc,'D'+n,'count',q);
    const r=i>=7?[column(misc,'E'+n,'count',q*16),column(misc,'F'+n,'price',72)]:[null,null];
    rent(cn,a,z,...r,out(misc,'G'+n,'C'+n+'*D'+n+(i>=7?'+E'+n+'*F'+n+'*$C$7':'')));
  }
  for(const [n,ref] of [[49,'G11:G12'],[50,'G15:G17'],[51,'G13:G14'],[52,'G18:G21']]){
    const isMeasure=n<=50;
    const cond='Delivery!C6='+(n%2===0?'1':'0');
    let x='IF(Delivery!C9=1,SUM(Delivery!'+ref+'),IF('+cond+',Basis!F'+(isMeasure?19:20)+',0))';
    if(isMeasure)x='IF('+aux.measure.switch+'=1,IF('+cond+','+aux.measure.result+',0),'+x+')';
    formula(m,'F'+n,x);
  }
  formula(m,'F44','IF('+shipping.switch+'=1,'+shipping.amount+',SUM(Basis!F17:F18))');
  formula(b,'F30',gate('AND(COUNT(F17,D30)=2,D30>=0,D30<=1)','IF('+shipping.switch+'=1,'+shipping.pack+',F17*D30)'));
  formula(sc,'D6',gate('D33=1','IF('+aux.tool.switch+'=1,'+aux.tool.cost+',Basis!F26)'));
  ratePlan(shared,aux);
  commercial(shared);
  const byKey=k=>{const [s,a]=k.split('!');return [tabs[s],a];};
  const data=()=>({fields,tables,switches,labels,graph:snapshot(book)});
  function apply(changes, hours) {
    for(const [i,j] of jobs.entries())input(tabs.Plan,'D'+j.row,hours[i],'#,##0.00');
    for(const [k,v] of Object.entries(changes)){
      if(!Object.hasOwn(fields,k))throw RangeError('Unsupported parameter');
      const kind=fields[k], [min,max,scale]=kinds[kind];
      const multiplier=kind==='flag'?1:kind==='fx'?10000:100;
      if(!Number.isFinite(v)||v<min||v>max||Math.abs(v*multiplier-Math.round(v*multiplier))>1e-5)throw RangeError('Invalid parameter');
      const [s,a]=byKey(k);
      const val=scale===10000?v/scale:scale===.01?Math.round(v*100)/10000:v;
      const r=s.getRange(a);
      if(r.formulas[0][0])r.clear({applyTo:'contents'});
      input(s,a,val,scale===.01?pct:kind==='flag'?'0':kind==='wan'?'#,##0.000000':kind==='fx'?'0.0000':cash);
    }
    for(const it of originals){
      const s=tabs[it.tab];
      if(Object.hasOwn(changes,name(s,it.price)))put(s,it.ref,t('已调价','Adjusted'));
    }
  }
  return {data,apply};
}

function ratePlan(c,aux){
  const {m,b,crew,jobs,project,en,t,ink,put,input,formula,gate,head,total,numeric,sheet,panel,column,out,name,sub,labels,LETTER}=c;
  const r=sheet('Resources',[102,218,91,88,88,88,88,95,88,88,88,88,95,90,110],49,
    'Make or Buy · 工价（元/小时）与工时比例','Make or Buy · hourly rates & work shares');
  const locations=t(['上海','大连','昆山','国内外购','海外外购'],['Shanghai','Dalian','Kunshan','Buy CN','Buy abroad']);
  head(r,3,'O',[...t(['阶段','工种'],['Stage','Work']),...locations,...locations.map(v=>v+' %'),...t(['占比合计','综合工价'],['Sum','Blended'])],ink);
  const plan=sheet('Plan',[112,230,104,98,114,130,110,114,124],50,'人力计划与计入工时','Hours & staffing plan');
  head(plan,3,'J',t(['阶段','工种','手动工时','按月 1/0','小时/人月','合计人月','计划工时','选用工时','计入工时'],
    ['Stage','Activity','Hours','Plan 1/0','H/month','Months','Planned h','Selected','Applied h']),ink);
  const monthly=sheet('Monthly',[234,80,...Array(12).fill(74),98],174,'月度人数 · 允许小数','Monthly staffing · FTE');
  head(monthly,3,'P',[...t(['工种','年'],['Activity','Year']),...Array.from({length:12},(_,i)=>String(i+1)),t('人月','Months')],ink);
  const plans=panel('plan','人力计划',['按月','小时/人月','合计人月','计划工时','实际计入'],'手动工时在上方在线试算区调整。启用专项工时测算时专项结果优先，其次按月计划，最后为手动值。');
  const monthlyRows=panel('plan','月度人员安排',Array.from({length:12},(_,i)=>(i+1)+' 月'),'2025 至 2028 年的每月人数，允许小数。人力计划中开启「按月」才切换工时。');
  const panels=[];
  const sectionNames=['电气设计','机械设计','厂内安装调试','客户现场','项目管理','培训与陪产'];
  for(const label of sectionNames)panels.push(panel('resources',label,['上海','大连','昆山','国内外购','海外外购','合计 %','元 / h','人工费'],
    '上格为工时占比（%），下格为工价（元/小时）。每行占比合计须为 100%。前三列为自制。海外差旅只加在自制工价上。'));
  const derived={14:'D39',16:'D10+Basis!D38',17:'D10+Basis!D38',19:'D13',20:'D14',22:'D16',23:'D17',
    25:'D6+Basis!D38',26:'D5',28:'D27+Basis!D38',29:'D27',31:'D30+Basis!D38',32:'D30',
    34:'D33+Basis!D38',36:'(D35+Basis!D38)*0.3+(D23+Manpower!J23)*0.7',37:'D35',39:'D38+Basis!D38',
    40:'D38',42:'D41+Basis!D38',43:'AVERAGE(Manpower!E25,Manpower!E39,Manpower!E36)'};
  const base={14:330,16:300,17:300,19:195,20:330,22:300,23:300,25:280,26:210,28:460,29:390,31:330,32:260,34:220,36:329,37:325,39:330,40:260,42:355,43:313,45:190,46:285};
  const expected=new Map([[4,aux.tool],[5,aux.sim],[6,aux.vc],[14,aux.robot],[20,aux.robot]]);
  for(const [i,job] of jobs.entries()){
    const n=job.row, [,eng,hours,make,buy,ratio]=crew[n-4]||[];
    const group=n<9?1:n<12?0:n<18?2:n<24?3:n<=42?4:5;
    const label=job.name,work=t(label,eng||({43:'Training',45:'Standby CN',46:'Standby abroad'})[n]);
    const stage=t(sectionNames[group],['Controls','Mechanical','Plant','Customer','Management','Other'][group]);
    const full=sectionNames[group]+' · '+label;
    labels[n]=full;
    for(const s of [r,plan]){put(s,'B'+n,stage);put(s,'C'+n,work);}
    const manual=hours?hours[c.cfg.index]:c.other[n-43][2];
    input(plan,'D'+n,manual,'#,##0.00');
    const use=column(plan,'E'+n,'flag',0), unit=column(plan,'F'+n,'positive',200);
    const start=4+4*i;
    for(let year=0;year<4;year++){
      const j=start+year;
      put(monthly,'B'+j,stage+' · '+work);put(monthly,'C'+j,2025+year);
      const monthCols=[...'DEFGHIJKLMNO'];
      const grid=monthly.getRange('D'+j+':O'+j);
      grid.values=[Array(12).fill(0)];grid.format.fill='#FFF1CB';grid.format.font.color='#174FA1';
      grid.setNumberFormat('0.00');
      monthlyRows(full+' · '+(2025+year),...monthCols.map(col=>column(monthly,col+j,'count')));
      out(monthly,'P'+j,'SUM(D'+j+':O'+j+')');
    }
    const months=out(plan,'G'+n,'SUM(Monthly!P'+start+':P'+(start+3)+')');
    const planned=out(plan,'H'+n,'F'+n+'*G'+n);
    out(plan,'I'+n,'IF(E'+n+'=1,H'+n+',D'+n+')');
    const a=expected.get(n);
    const applied=out(plan,'J'+n,a?'IF('+a.switch+'=1,'+(n===20?a.site:a.result)+',I'+n+')':'I'+n);
    plans(full,use,unit,months,planned,applied);
    out(m,'D'+n,applied,'#,##0.00');
    const sh=base[n]||make||165;
    const rates=[sh,Math.round(sh*.80),Math.round(sh*.87),buy||Math.round(sh*.62),Math.round((buy||sh*.62)*1.8)];
    const shares=[ratio??(n===43?1:0),0,0,ratio===undefined?+(n===45):1-ratio,+(n===46)];
    const fields=[];
    for(let j=0;j<5;j++){
      const col=LETTER[3+j], sc=LETTER[8+j];
      let value=rates[j];
      const def=j===0?derived[n]:n===45&&j===3?'AVERAGE(G23,G20,G18)':n===46&&j===4?'AVERAGE(Basis!D39:F39)':null;
      if(def){out(r,col+n,def);value=undefined;}
      fields.push([column(r,sc+n,'share',shares[j]),column(r,col+n,'price',value)]);
    }
    const sum=out(r,'N'+n,'SUM(I'+n+':M'+n+')',pct);
    const travel=[19,20,22,23,26,29,32,34,37,40,42].includes(n);
    if(travel)formula(m,'J'+n,'IF(Delivery!C4=1,'+(n<=23?'MAX(0,Basis!F37-Basis!D38)':'Basis!F37')+',0)');
    else put(m,'J'+n,0);
    const internal='D'+n+'*I'+n+'+E'+n+'*J'+n+'+F'+n+'*K'+n;
    const external='G'+n+'*L'+n+'+H'+n+'*M'+n;
    const mix=out(r,'O'+n,gate('AND(COUNT(D'+n+':M'+n+')=10,MIN(D'+n+':M'+n+')>=0,ROUND(N'+n+',6)=1)',
      internal+'+'+external+'+Manpower!J'+n+'*SUM(I'+n+':K'+n+')'));
    out(m,'G'+n,'IF(I'+n+'>0,('+internal.replace(/[DEF]\d+|[IJK]\d+/g,k=>'Resources!'+k)+')/I'+n+',0)');
    out(m,'H'+n,'IF(I'+n+'<1,('+external.replace(/[GHLM]\d+/g,k=>'Resources!'+k)+')/(1-I'+n+'),0)');
    out(m,'I'+n,'ROUND(SUM(Resources!I'+n+':K'+n+'),6)',pct);
    out(m,'E'+n,gate('COUNT('+mix+')=1',mix));
    panels[group](label,...fields,sum,mix,name(m,'F'+n));
  }
  for(const [n,title] of [[47,t('每行 I 至 M 占比合计须为 100%。D 至 H 为五地工价，黄色单元格可修改。','I:M must sum to 100%. D:H are hourly rates. Yellow cells are editable.')],[48,t('自制包括上海、大连、昆山。综合工价已计入对应差旅补差。','In-house includes Shanghai, Dalian and Kunshan. Blended rates include applicable travel.')]])sub(r,n,'O',title);
  sub(plan,48,'J',t('优先使用启用的辅助测算，再按月计划，最后使用手动工时。','Priority order · selected estimates, monthly plan, manual hours.'));
  sub(m,57,'J',t('工时见 Plan，工价和占比见 Resources。黄色为模拟输入，综合工价含适用的差旅补差。','See Plan for hours and Resources for regional rates and allocation. Yellow cells are simulated inputs.'));
}
