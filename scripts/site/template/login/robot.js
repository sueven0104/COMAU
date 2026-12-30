import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';

export const point=(...a)=>new T.Vector3(...a);
const tau=Math.PI*2;
const steel=(c,m=.65,r=.34)=>new T.MeshStandardMaterial({color:c,metalness:m,roughness:r});
const paint=(color)=>new T.MeshPhysicalMaterial({color,metalness:.54,roughness:.32,clearcoat:.58,clearcoatRoughness:.22});
const enamel=paint(0x1965cf),azure=paint(0x0c4fbb),navy=paint(0x103d85), lip=steel(0x131e33,.6,.32);
const metal=steel(0xa4b4c8,.84,.28),edge=steel(0xe0edfb,.9,.20),iron=steel(0x39485b,.78,.29);
const black=steel(0x0b1120,.30,.39),rubber=steel(0x101726,.18,.47),titanium=steel(0x607084,.78,.22);
const brass=steel(0xf69751,.76,.32),warning=steel(0xff741a,.22,.34);
const ice=new T.MeshBasicMaterial({color:0x82e3ff}),led=new T.MeshBasicMaterial({color:0x26b2ff});
const geometries=new Map();
const geom=(id,build)=>{if(!geometries.has(id))geometries.set(id,build());return geometries.get(id)};
export function group(parent,x=0,y=0,z=0){
  const g=new T.Group();parent.add(g);g.position.set(x,y,z);return g;
}
function mesh(parent,g,m,x,y,z){
  const o=new T.Mesh(g,m);o.position.set(x,y,z);parent.add(o);
  o.castShadow=!m.isMeshBasicMaterial;o.receiveShadow=o.castShadow;return o;
}
function box(p,m,x,y,z,a,b,c,rad=0){
  const g=geom('b'+[a,b,c,rad],()=>rad?new RoundedBoxGeometry(a,b,c,2,rad):new T.BoxGeometry(a,b,c));
  return mesh(p,g,m,x,y,z);
}
export function disc(p,m,x,y,z,r,h,axis='y',rt=r,n=56){
  const o=mesh(p,geom('c'+[r,h,rt,n],()=>new T.CylinderGeometry(rt,r,h,n)),m,x,y,z);
  if(axis==='z')o.rotation.x=Math.PI/2;
  if(axis==='x')o.rotation.z=-Math.PI/2;
  return o;
}
function ring(p,m,x,y,z,r,t,axis='y',arc=tau){
  const o=mesh(p,geom('t'+[r,t,arc],()=>new T.TorusGeometry(r,t,8,80,arc)),m,x,y,z);
  if(axis==='y')o.rotation.x=-Math.PI/2;
  if(axis==='x')o.rotation.y=Math.PI/2;
  return o;
}
function bolts(p,x,y,z,r,n,size,axis='z',offset=0){
  for(let i=0;i<n;i++){
    const a=offset+i*tau/n,xx=x+r*Math.cos(a),c=r*Math.sin(a);
    const screw=(material,delta,rr,h,s=12)=>disc(p,material,xx,axis==='z'?y+c:y+delta,axis==='z'?z+delta:z+c,rr,h,axis,rr,s);
    screw(lip,0,size*1.26,size*.45);
    screw(metal,size*.32,size,size*.5);
    screw(black,size*.60,size*.47,size*.08,6);
  }
}
function profile(parent,pts,w,bevel,m,z=0){
  const shape=new T.Shape();
  pts.forEach(([x,y],i)=>i?shape.lineTo(x,y):shape.moveTo(x,y));shape.closePath();
  const geo=new T.ExtrudeGeometry(shape,{depth:w-bevel*2,bevelThickness:bevel,bevelSize:bevel,bevelSegments:4,steps:1,curveSegments:12});
  return mesh(parent,geo,m,0,0,z-w/2+bevel);
}
function tube(parent,points,r,mat,n=36){
  const curve=new T.CatmullRomCurve3(points.map(p=>point(...p)));
  return mesh(parent,new T.TubeGeometry(curve,n,r,10,false),mat,0,0,0);
}
function joint(g,x,y,z,R,thickness,color){
  const p=group(g,x,y,z),h=thickness/2;
  const d=(m,r,a,b,n)=>disc(p,m,0,0,a,r*R,b,'z',r*R,n);
  d(color,1,0,thickness);
  for(const sign of [-1,1]){
    const f=h*sign;
    d(navy,.965,f,.035);
    d(metal,.93,f+sign*.026,.033);
    d(iron,.87,f+sign*.05,.036);
    d(lip,.74,f+sign*.076,.034);
    d(color,.67,f+sign*.101,.038);
    d(navy,.54,f+sign*.13,.023);
    d(titanium,.455,f+sign*.146,.022);
    d(black,.41,f+sign*.16,.024);
    d(iron,.305,f+sign*.173,.025);
    d(lip,.26,f+sign*.188,.009);
    ring(p,edge,0,0,f+sign*.056,R*.903,.008,'z');
    ring(p,led,0,0,f+sign*.161,R*.428,.012,'z');
    ring(p,ice,0,0,f+sign*.164,R*.428,.009,'z',1.09).rotation.z=.20;
    if(sign>0)bolts(p,0,0,f+.072,R*.815,12,R*.039);
  }
  return p;
}
// Static details are grouped by material within each kinematic link, not across joints.
export function batch(p){
  for(const g of [...p.children])if(g.isGroup)batch(g);
  const children=new Map();
  p.children.filter(c=>c.isMesh&&!c.userData.keep).forEach(c=>{
    if(!children.has(c.material))children.set(c.material,[]);
    children.get(c.material).push(c);
  });
  for(const [mat,items] of children){
    if(items.length<2)continue;
    const parts=items.map(o=>{
      o.updateMatrix();const a=o.geometry.index?o.geometry.toNonIndexed():o.geometry.clone();
      a.applyMatrix4(o.matrix);p.remove(o);return a;
    });
    const g=mergeGeometries(parts);if(g)mesh(p,g,mat,0,0,0);
    parts.forEach(geo=>geo.dispose());
  }
}
function hydraulic(p,r,sleeve){
  const g=group(p);
  const m=sleeve?iron:edge;
  disc(g,m,0,.5,0,r,1);
  for(const f of [0,.07,.92,.99])disc(g,f===.92?metal:black,0,f,0,r*1.15,.031);
  return g;
}
function span(g,a,b){
  const axis=b.clone().sub(a);
  g.position.copy(a);g.scale.y=axis.length();g.quaternion.setFromUnitVectors(point(0,1,0),axis.normalize());
}
export function buildArm(root,word,mark){
  const x=-1.32;
  const foot=group(root,x,0,0);
  const stack=(p,parts)=>{for(const [m,y,r,h,top] of parts)disc(p,m,0,y,0,r,h,'y',top)};
  stack(foot,[[lip,.036,.94,.07],[iron,.084,.9,.026],[metal,.102,.89,.014],[black,.13,.84,.05],[navy,.165,.78,.035],[azure,.23,.75,.13,.70],[azure,.36,.70,.13,.59],[iron,.445,.60,.045],[black,.49,.57,.05],[titanium,.526,.6,.024],[navy,.56,.6,.04]]);
  ring(foot,led,0,.145,0,.84,.01);bolts(foot,0,.105,0,.818,16,.031,'y');
  const pivot=group(foot);
  stack(pivot,[[azure,.63,.615,.12,.59],[enamel,.73,.59,.1,.55],[navy,.81,.53,.07]]);
  for(let j=0;j<48;j++){
    const a=j*tau/48;
    box(pivot,j%4?metal:ice,.595*Math.sin(a),.66,.595*Math.cos(a),.009,j%4?.022:.045,.008).rotation.y=a;
  }
  box(pivot,azure,-.10,.879,0,.97,.46,.92,.108);
  box(pivot,navy,-.4,.84,-.26,.69,.37,.53,.08);
  box(pivot,black,-.751,.83,-.25,.057,.245,.414,.029);
  for(let i=0;i<5;i++)box(pivot,metal,-.785,.77+i*.033,-.25,.014,.008,.31);
  const base=group(pivot,0,1.09,0),upper=group(base);
  profile(upper,[[0,-.37],[.42,-.36],[1.54,-.246],[2.10,-.26],[2.14,.265],[1.49,.265],[.72,.34],[.31,.389],[0,.35]],.53,.057,enamel);
  for(const sign of [1,-1]){
    const z=sign*.284;
    profile(upper,[[.47,-.294],[1.56,-.19],[1.80,-.185],[1.73,.187],[.59,.24],[.482,.15]],.047,.018,azure,z);
    profile(upper,[[.67,-.236],[1.62,-.15],[1.67,-.105],[1.51,-.066],[.72,-.112]],.012,.01,navy,z+.023*sign);
    box(upper,metal,1.17,.175,z+.03*sign,1.035,.018,.015,.005).rotation.z=-.042;
    for(let i=0;i<8;i++)box(upper,lip,.76+i*.065,.035,z+.027*sign,.028,.106,.014,.006).rotation.z=-.21;
  }
  box(upper,lip,1.43,.008,.32,.272,.128,.014,.008);
  box(upper,warning,1.36,.008,.331,.08,.085,.008);
  for(let j=0;j<4;j++)box(upper,metal,1.479,.043-j*.022,.329,.11,.006,.006);
  joint(upper,0,0,.028,.481,.928,enamel);
  disc(base,iron,0,0,-.59,.30,.43,'z');
  for(let j=0;j<10;j++)disc(base,black,0,0,-.62-j*.022,.314,.013,'z');
  const elbow=group(upper,2.08,0,0);
  const fore=group(elbow);
  const side=group(fore,0,0,.038);
  profile(side,[[-.43,-.19],[-.315,-.32],[.44,-.303],[.95,-.259],[1.94,-.183],[2.35,-.15],[2.42,.155],[1.72,.212],[.66,.30],[.11,.332],[-.45,.261]],.516,.043,enamel);
  box(side,azure,-.505,.028,0,.497,.54,.61,.08);
  box(side,lip,-.784,.028,0,.105,.487,.53,.046);
  for(let i=0;i<8;i++)box(side,black,-.746,.018-i*.043+.194,.266,.067,.015,.068,.005);
  for(const sign of [1,-1]){
    profile(side,[[.40,-.266],[1.86,-.149],[1.92,.153],[.424,.249]],.025,.013,azure,sign*.267);
    box(side,navy,1.15,-.151,.289*sign,1.33,.015,.013).rotation.z=.078;
    box(side,metal,1.1,.18,.289*sign,1.21,.009,.01).rotation.z=-.062;
    for(let i=0;i<4;i++)disc(side,metal,i<2?.48:1.822,i%2?.141:-.132,sign*.29,.014,.015,'z',.014,8);
  }
  const image=(p,texture,w,h,x,y,z)=>{
    const material=new T.MeshBasicMaterial({map:texture,transparent:true,depthWrite:false,opacity:.95});
    const m=mesh(p,new T.PlaneGeometry(w,h),material,x,y,z);m.renderOrder=2;
  };
  image(side,word,1.038,.179,1.13,.017,.294);
  joint(fore,0,0,.017,.38,.757,enamel);
  image(fore,mark,.107,.107,0,0,.591);
  image(upper,mark,.13,.13,0,0,.692);
  const shaft=(p,m,x,r,h,top=r,n=56)=>disc(p,m,x,0,0,r,h,'x',top,n);
  for(const a of [[navy,1.964,.304,.08],[iron,2.026,.3,.062],[metal,2.071,.275,.028],[black,2.115,.261,.07],[enamel,2.248,.261,.215,.205],[navy,2.39,.208,.084],[metal,2.44,.205,.034]])shaft(side,...a);
  joint(fore,2.50,0,0,.241,.425,azure);
  const wrist=group(fore,2.5,0,0);
  for(const a of [[enamel,.197,.199,.28,.164],[navy,.36,.174,.059],[metal,.406,.169,.033],[iron,.456,.154,.065],[black,.527,.175,.077],[titanium,.593,.147,.058],[brass,.649,.149,.054],[iron,.729,.127,.114,.11],[metal,.808,.11,.045],[black,.869,.101,.083],[brass,.964,.076,.126,.068],[titanium,1.073,.094,.115],[brass,1.189,.077,.129,.049],[edge,1.266,.036,.044],[black,1.299,.025,.04]])shaft(wrist,...a);
  for(let i=0;i<7;i++)shaft(wrist,lip,.719+i*.014,.13-i*.002,.008);
  for(let i=0;i<3;i++)shaft(wrist,brass,1.011+i*.018,.092,.008);
  shaft(wrist,ice,.577,.15,.018);
  shaft(wrist,metal,1.344,.009,.056);
  box(wrist,lip,.558,.144,.019,.21,.143,.189,.02);
  tube(wrist,[[.42,.18,.04],[.67,.22,.038],[.85,.147,.033],[1.13,.109,.025],[1.308,.042,.015]],.02,metal);
  for(let i=0;i<3;i++){
    const offset=i*.074-.074;
    tube(fore,[[-.54,.17,offset],[-.38,.627,offset],[.077,.714,offset],[.76,.44,offset],[1.25,.36,offset],[1.897,.324,offset],[2.161,.209,offset]],i===1?.059:.041,i===0?navy:rubber);
  }
  for(let i=0;i<3;i++){
    const at=[.897,1.47,1.782][i];
    box(fore,iron,at,.339-i*.026,0,.084,.181,.345,.024);
    box(fore,titanium,at,.402-i*.026,0,.021,.057,.355,.008);
  }
  tube(upper,[[.073,.388,-.13],[.499,.451,-.12],[1.012,.42,-.114],[1.695,.37,-.11],[1.95,.301,-.105]],.048,black);
  tube(upper,[[.09,.385,.105],[.455,.476,.11],[1.62,.37,.102],[1.946,.319,.102]],.024,navy);
  const hoses=[];
  function hose(p,r,m,fn){
    const steps=36,segs=9;
    const geo=new T.TubeGeometry(new T.LineCurve3(point(0,0,0),point(1,0,0)),steps,r,segs,false);
    const pipe=mesh(p,geo,m,0,0,0);pipe.userData.keep=true;pipe.frustumCulled=false;
    const path=new T.CatmullRomCurve3([]);
    const pos=geo.attributes.position,norm=geo.attributes.normal;
    const v=point(),dir=point(),normal=point(),binormal=point();
    hoses.push(()=>{
      path.points=fn();
      for(let i=0;i<=steps;i++){
        path.getPoint(i/steps,v);path.getTangent(i/steps,dir);
        if(!i)normal.set(0,0,1);
        binormal.crossVectors(dir,normal).normalize();normal.crossVectors(binormal,dir).normalize();
        for(let j=0;j<=segs;j++){
          const u=tau*j/segs,c=-Math.cos(u),s=Math.sin(u),index=i*(segs+1)+j;
          const x=c*normal.x+s*binormal.x,y=c*normal.y+s*binormal.y,z=c*normal.z+s*binormal.z;
          pos.setXYZ(index,v.x+r*x,v.y+r*y,v.z+r*z);norm.setXYZ(index,x,y,z);
        }
      }
      pos.needsUpdate=norm.needsUpdate=true;
    });
  }
  const turn=(x,y,z,a)=>point(x*Math.cos(a)-y*Math.sin(a),x*Math.sin(a)+y*Math.cos(a),z);
  for(let i=0;i<3;i++){
    const z=(i-1)*.071;
    hose(fore,i===1?.036:.027,i===1?rubber:i===0?navy:black,()=>{
      const a=wrist.rotation.z;
      return [point(1.739,.348,z),point(1.91,.478,z),point(2.37,.493,z),point(2.75,.308,z),turn(.44,.263,z,a).add(wrist.position),turn(.548,.183,z,a).add(wrist.position)];
    });
  }
  for(let i=0;i<2;i++)hose(base,.054,i?lip:rubber,()=>[
    point(-.408,-.184,-.24+i*.128),point(-.95,.112,-.2+i*.128),turn(.71,.726,-.14+i*.128,upper.rotation.z),turn(1.46,.585,-.14+i*.128,upper.rotation.z),turn(2.08,0,0,upper.rotation.z).add(turn(-.5,.04,-.16+i*.128,fore.rotation.z+upper.rotation.z))]);
  const cylinder=hydraulic(base,.103,true),rod=hydraulic(base,.057,false);
  batch(foot);
  const tip=point(),piston=point(-.552,-.197,.242);
  return {tip,update(t,focus,burst){
    // Circular seam on the rotor. Solve yaw in plan, then two planar axes
    // for the wrist center. Tool angle remains independent of the elbow.
    const phase=1.43+.832*Math.sin(t*.49-.75)+.144*Math.cos(t*.98);
    tip.set(1.15+.704*Math.cos(phase),.92,.704*Math.sin(phase));
    const d=Math.hypot(tip.x-x,tip.z),pitch=-1.068+.123*Math.cos(t*.49)+.065*focus;
    const wx=d-1.372*Math.cos(pitch), wy=tip.y-1.09-1.372*Math.sin(pitch);
    const a=Math.acos(T.MathUtils.clamp((wx*wx+wy*wy-2.08**2-2.50**2)/(2*2.08*2.50),-1,1));
    pivot.rotation.y=-Math.atan2(tip.z,tip.x-x);
    upper.rotation.z=Math.atan2(wy,wx)+Math.atan2(2.5*Math.sin(a),2.08+2.50*Math.cos(a));
    fore.rotation.z=-a;
    wrist.rotation.z=pitch-upper.rotation.z+a;
    const end=turn(1.18,.341,.24,upper.rotation.z),mid=piston.clone().lerp(end,.618);
    span(cylinder,piston,mid);span(rod,mid,end);
    for(const update of hoses)update();
  }};
}

export function buildFixture(scene){
  const g=group(scene,1.15);
  for(const [m,y,r,h,top] of [[black,.053,1.061,.105],[iron,.116,1.009,.034],[titanium,.146,.985,.025],[black,.196,.962,.074],[navy,.273,.924,.078],[lip,.364,.846,.138],[iron,.468,.81,.069],[black,.527,.837,.05],[metal,.568,.919,.05],[iron,.633,.941,.085],[titanium,.697,.913,.042],[black,.734,.779,.04],[iron,.799,.762,.096],[edge,.858,.754,.018],[metal,.883,.726,.033],[iron,.897,.698,.021]]){
    disc(g,m,0,y,0,r,h,'y',top);
  }
  ring(g,led,0,.253,0,.938,.014);ring(g,ice,0,.257,0,.937,.004);
  ring(g,edge,0,.678,0,.933,.009);ring(g,metal,0,.911,0,.701,.01);
  for(let i=0;i<48;i++){
    const a=i*tau/48;
    box(g,i%4?iron:metal,.843*Math.cos(a),.384,.843*Math.sin(a),.024,.116,.047).rotation.y=-a;
    if(i%4===0)box(g,lip,.704*Math.cos(a),.79,.704*Math.sin(a),.194,.088,.144,.012).rotation.y=-a;
  }
  bolts(g,0,.717,0,.856,18,.027,'y');
  for(const [r,m] of [[.60,edge],[.564,lip],[.43,edge],[.412,black],[.319,edge],[.261,black]])ring(g,m,0,.910,0,r,.011);
  for(let i=0;i<12;i++){
    const a=i*tau/12;
    disc(g,lip,.50*Math.cos(a),.912,.50*Math.sin(a),.046,.006);
    ring(g,titanium,.50*Math.cos(a),.916,.50*Math.sin(a),.049,.004);
  }
  disc(g,black,0,.909,0,.26,.009);
  batch(g);
}
