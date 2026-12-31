// Front door, viewed from outside the vehicle. All edge returns follow the
// same stamped panel so the highlights stay continuous as the door turns.
function door(part) {
  const {sin,cos,PI,max,min,sqrt,hypot,floor,round,exp}=Math;
  const mix=(a,b,t)=>a+(b-a)*t;
  const smooth=x=>{const t=max(0,min(1,x));return t*t*(3-2*t);};
  function skin(x,y,z=0){
    const waist=smooth((y+.4)/.34);
    const crown=.07-.027*x*x-.061*(y+.92)**2;
    const crease=y+.58-.054*x;
    const recess=exp(-((x-1.67)**2/.193+(y+.458)**2/.009));
    const depth=crown-.28*max(y,0)-.093*waist-.067*recess+
      .063*exp(-((crease/.15)**2))-.064*smooth((-y-1.54+.04*x)/.35);
    return [x,y+.059*x-.008*x*x,depth+z];
  }
  function sweep(n,profile,place,tone=0,grid=[0,0],detail=false){
    const m=profile.length-1;
    part(n,m,(u,v)=>skin(...place(u,...profile[round(v*m)])),{tone,grid,detail});
  }
  function surface(u,v,z=0){
    const tip=v>.9?1-sqrt(1-((v-.9)/.1)**2):0;
    const left=-2.8+.15*v+.18*tip;
    const right=2.84-.19*v*v-.175*tip;
    return skin(mix(left,right,u),-.06-2.27*v-.045*sin(u*PI)*v,z);
  }
  part(100,52,(u,v)=>surface(u,v),{tone:0,grid:[32,14]});
  part(48,24,(u,v)=>surface(u,v,-.184),{tone:1,grid:[18,8]});
  const lip=[[0,0],[.002,.005],[.004,.001],[.006,-.028],[.006,-.142],[.003,-.177],[0,-.184]];
  for(const side of [0,1]){
    for(const vertical of [false,true]){
      part(64,lip.length-1,(u,v)=>{
        const [f,z]=lip[round(v*(lip.length-1))],k=side?1-f:f;
        return vertical?surface(k,u,z):surface(u,k,z);
      },{tone:2,grid:[16,0]});
    }
  }
  // The window opening has a rolled rim and a recessed rubber seal.
  const path=[[-2.706,-.104],[-2.682,.104],[-2.346,.525],[-1.742,1.18],
    [-1.128,1.693],[-.59,1.923],[.08,2.049],[.96,2.112],[2.02,2.105],
    [2.43,2.047],[2.594,1.92],[2.63,1.57],[2.679,.85],[2.735,-.10]];
  function rail(u) {
    const s=max(0,min(1,u))*(path.length-1),k=min(floor(s),path.length-2),t=s-k;
    const a=path[max(0,k-1)],b=path[k],c=path[k+1],d=path[min(path.length-1,k+2)];
    return b.map((v,i)=>v+.5*t*(c[i]-a[i]+t*(2*a[i]-5*v+4*c[i]-d[i]+t*(3*(v-c[i])+d[i]-a[i]))));
  }
  function frame(u,w,z) {
    const [x,y]=rail(u),[x1,y1]=rail(u-.0001),[x2,y2]=rail(u+.0001);
    const k=w*(1+.15*cos(PI*u)**6)/hypot(x2-x1,y2-y1);
    return [x-(y2-y1)*k,y+(x2-x1)*k,z];
  }
  sweep(180,[[-.1,-.16],[-.1,-.024],[-.09,.01],[-.063,.035],[.064,.034],[.09,.015],
    [.102,-.018],[.1,-.14],[.065,-.18],[-.071,-.18],[-.1,-.16]],frame,0,[58,4]);
  sweep(180,[[-.096,-.118],[-.142,-.089],[-.15,-.01],[-.119,.012],[-.084,.012]],frame,1);
  sweep(180,[[.03,.035],[.062,.05],[.093,.035],[.106,0]],frame,2);
  sweep(12,[[0,-.05],[.045,.033],[.93,.022],[1,-.036]],
    (u,v,z)=>[-2.736+.634*u+(.625-.616*u)*v,-.07+.68*u,z],1,[5,3]);
  const strip=(u,h,z)=>[-2.79+5.61*u,h,z];
  sweep(96,[[-.12,.033],[-.077,.058],[-.05,.06],[-.017,.046],[-.012,-.048],[-.08,-.138]],strip,1);
  sweep(96,[[-.135,.025],[-.115,.062],[-.09,.062],[-.076,.042]],strip,2);
  // Flush outer handle with a shallow finger recess.
  sweep(72,[[1,.005],[.89,.024],[.74,.02],[.30,.023],[.001,.034]],
    (u,r,z)=>[1.67+.523*r*cos(2*PI*u),-.458+.15*r*sin(2*PI*u),z],1);
  part(42,18,(u,v)=>{
    const a=v*2*PI, d=sin(PI*u)**.35;
    return skin(1.11+1.14*u,-.422+.062*d*cos(a),.038+.108*d+.057*d*sin(a));
  },{tone:2,grid:[12,0]});
}

function fender(part) {
  const {sin,cos,hypot,exp} = Math, U = 192, V = 80;
  const mix = (a,b,t) => a+(b-a)*t;
  const ease = (a,b,x) => {
    const t = Math.min(1,Math.max(0,(x-a)/(b-a)));
    return t*t*(3-2*t);
  };
  const crest = x => .77+.092*x-.008*x*x;
  const hood = x => 1.29+.133*x-.013*x*x+.23*ease(2.04,3.28,x);
  const cx = -.49, cy = -1.78, radius = 2.08, span = 2.67;
  const post = t => 2.76-.095*cos(t*3.36)-.12*ease(.67,1,t);
  const arc = t => [cx+radius*cos(span*(1-t)),cy+radius*sin(span*(1-t))];
  const [ax,ay] = arc(0), [bx,by] = arc(1);
  // Continuous stamping. The rolled hood edge and sharp belt line sit
  // above the flared arch. All added details conform to this same crown.
  function crown(x,y) {
    const d=hypot(x-cx,y-cy)-radius, k=y-crest(x);
    const body=.12-.038*(x+.27)**2-.047*(y-.02)**2;
    const flare=.33-.19*ease(.10,.32,d)-.14*ease(.28,.95,d)+.028*exp(-(((d-.115)/.045)**2));
    const ridge=.065*exp(-((k/.078)**2))+.042*ease(-.19,0,k);
    const roll=-.43*ease(.01,hood(x)-crest(x)+.11,k);
    return body+flare+ridge+roll+.055*ease(-1.61,-1.33,y-.075*x);
  }
  // The lower boundary runs from the bumper tab around the open wheel
  // arch to the rocker. Its UV columns fan out towards the shoulder.
  function panel(u,v) {
    let x,y;
    const t=(u-.125)/.6875, s=v/.675;
    if (v<=.675) {
      if (t<0) {
        const w=u/.125;
        x=mix(-3.29+.84*ease(.025,.94,s),mix(ax,-2.09,s),w);
        const edge=mix(-.46,ay,w)+.045*sin(w*Math.PI);
        y=mix(edge,crest(x),s);
      } else if (t<=1) {
        const [px,py]=arc(t);
        x=mix(px,mix(-2.09,1.99,t),s);
        y=mix(py,crest(x),s);
      } else {
        const w=(u-.8125)/.1875;
        x=mix(mix(bx,1.99,s),post(s),w);
        y=mix(by+.095*w*w,crest(x),s);
      }
    } else {
      // The lamp cutout hooks back under the hood, opposite the A-pillar tip.
      const w=(v-.675)/.325;
      const a=u<.125?mix(-2.45,-2.09,u/.125):u<=.8125?mix(-2.09,1.99,t):
        mix(1.99,post(1),(u-.8125)/.1875);
      const nose=-.74*ease(0,.87,w)*(1-ease(0,.43,u));
      const rear=(.555*w*w-.045*sin(Math.PI*w))*ease(.65,1,u);
      x=a+nose+rear;
      y=mix(crest(x),hood(x),w);
    }
    return [x,y,crown(x,y)];
  }
  part(U,V,panel,{grid:[26,15],tone:0,detail:false});

  // Stamped return flanges, with rounded exposed hems and darker inner faces.
  function flange(n,edge,depth,sign) {
    const path = [[0,0],[.018,.006],[.032,.022],[.036,.045],[.034,.075],[.03,depth]];
    part(n,path.length-1,(u,v)=>{
      const k=v*(path.length-1), j=Math.min(path.length-2,Math.floor(k)), f=k-j;
      const offset=mix(path[j][0],path[j+1][0],f);
      const inset=mix(path[j][1],path[j+1][1],f);
      const [x,y,z]=edge(u), a=edge(Math.max(0,u-.0001)), b=edge(Math.min(1,u+.0001));
      const dx=b[0]-a[0],dy=b[1]-a[1],r=sign*offset/hypot(dx,dy);
      return [x+r*dy,y-r*dx,z-inset];
    },{grid:[12,1],tone:0,detail:false});
  }
  flange(U,t=>panel(t,0),.275,1);
  flange(U,t=>panel(t,1),.21,-1);
  flange(V,t=>panel(0,t),.135,-1);
  flange(V,t=>panel(1,t),.16,1);
  // Small recessed gill with one swept brightwork blade.
  function gill(lo,hi,z,tone) {
    part(32,3,(u,v)=>{
      const t=mix(lo,hi,v);
      const x=mix(1.43+.17*(1-t),2.49-.035*(1-t),u);
      const y=.11+.17*u+.055*u*u+t*(.245-.105*u);
      return [x,y,crown(x,y)+z+.007*sin(v*Math.PI)];
    },{grid:[1,1],tone,detail:true});
  }
  gill(0,1,.012,1);
  gill(.77,1,.036,2);
  gill(.33,.41,.026,3);
}

function hood(part) {
  const {abs, sin, PI, exp, sqrt, tanh, min, max, round} = Math;
  const bell = x => exp(-x*x);
  const corner = x => x>0 ? 1-sqrt(max(0,1-x*x)) : 0;
  // s runs across the stamping, t from the pointed nose to the windscreen.
  // All panels share the same crown and the creases fan out towards the cowl.
  function skin(s,t,z=0) {
    const a=abs(s), w=s*(1+.61*(t-.52)*(1-s*s));
    const span=2.48+.47*t*(2-t)-.31*corner(1-t/.105)-.19*corner((t-.937)/.063);
    const x=span*w, y=-2.40+4.48*t+.16*sqrt(w*w+.0025)+.17*w*w;
    const crown=.11-.155*w*w-.065*w**8-.265*(t-.68)**2-.078*(1-t)**5;
    const power=(.09+.106*sin(PI*t))*(1+tanh((.53-a)*28))*.5;
    const shoulder=.048*bell((a-.511)/.034)+.042*bell((a-.825)/.045)-.026*bell((a-.754)/.056);
    return [x,y,crown+power+shoulder+z];
  }
  // Matching edge samples leave two rectangular cells for the inset grilles.
  function panel(left,right,front,back) {
    const nx=right-left, ny=back-front;
    part(nx*5,ny*5,(u,v)=>skin((left+nx*u)/15,(front+ny*v)/22),{grid:[nx,ny],tone:0});
  }
  panel(-15,15,0,8);
  panel(-15,15,16,22);
  panel(-15,-7,8,16);
  panel(-3,3,8,16);
  panel(7,15,8,16);
  function sweep(n,profile,f,tone=0,grid=[0,0],detail=false) {
    const m=profile.length-1;
    part(n,m,(u,v)=>f(u,...profile[round(v*m)]),{tone,grid,detail});
  }
  // Hem wraps over the cut edge and turns back under the outer skin.
  function hem(n,edge) {
    sweep(n,[[0,0],[.007,-.009],[.011,-.024],[.011,-.075],[.008,-.092],
      [0,-.101],[-.037,-.101],[-.043,-.095],[-.046,-.082]],(u,d,h)=>{
        const [x,y,z]=edge(u);
        return [x*(1+d),y*(1+d),z+h];
      },0,[n/5,2]);
  }
  for(const side of [-1,1]) {
    hem(150,u=>skin(2*u-1,(1+side)/2));
    hem(110,u=>skin(side,u));

    // A rounded trapezoid cuts through the skin. Each perimeter sample
    // follows the slanted return into the throat, keeping the centre open.
    function vent(u,d,h) {
      const k=u*6;
      const a=k<1 ? k*2-1 : k<3 ? 1 : k<4 ? 7-k*2 : -1;
      const b=k<1 ? 1 : k<3 ? 2-k : k<4 ? -1 : k-5;
      const f=1/(a**6+b**6)**(1/6), x=f*a, y=f*b;
      const s=(1-d)*.086*x*(1+.105*y)+d*2*a/15;
      const t=(1-d)*(.13*y-.014*x)+d*4*b/22;
      return skin(side*(1/3+s),12/22+t,h);
    }
    sweep(120,[[1,0],[.75,0],[.46,0],[.27,.002],[.17,.009],[.08,.01],[0,0]],
      vent,0,[24,2]);
    sweep(120,[[0,0],[-.052,-.018],[-.083,-.044],[-.089,-.132],[-.128,-.15]],
      vent,1,[24,0]);
    // Four individual curved vanes. The outer ends bury into the turned lip.
    for(const row of [-.69,-.23,.23,.69]) {
      sweep(20,[[-.018,-.11],[-.011,-.072],[.008,-.027],[.013,-.022],
        [.016,-.033],[.012,-.052],[-.015,-.117],[-.018,-.11]],(u,d,h)=>{
          const a=u*2-1;
          return skin(side*(1/3+.084*a*(1+.105*row)),12/22+.13*row-.014*a+d,h+.012*(1-a*a));
        },3,[8,0]);
    }

    // Shallow reinforcement stampings on the underside only.
    const bead=[[-1,.005],[-.82,-.034],[-.62,-.135],[-.43,-.158],
      [.43,-.158],[.62,-.135],[.82,-.034],[1,.005]];
    sweep(70,bead,(u,d,h)=>skin(side*(.58+.22*u+d*.059),.075+.85*u,h),0,[16,2],true);
    sweep(70,bead,(u,d,h)=>skin(1.85*(u-.5),.50+side*(.375+.065*(2*u-1)**2)+d*.029,h),
      0,[22,2],true);
  }
}

export {door,fender,hood};
