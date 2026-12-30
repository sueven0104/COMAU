import * as T from 'three';
import {point,group,disc,batch} from './robot.js';

const tau=Math.PI*2;
function texture(w,h,paint){
  const c=document.createElement('canvas');c.width=w;c.height=h;paint(c.getContext('2d'),w,h);
  const map=new T.CanvasTexture(c);map.colorSpace=T.SRGBColorSpace;return map;
}
function spread(ctx,x,y,r,stops){
  const grad=ctx.createRadialGradient(x,y,0,x,y,r);
  for(const [p,ink] of stops)grad.addColorStop(p,ink);
  ctx.fillStyle=grad;ctx.fillRect(x-r,y-r,2*r,2*r);
}
function lighting(scene,renderer){
  // Photographic light boxes in a high dynamic range studio panorama. Long
  // strips are reflected by the bevels, cylindrical motors and turned metal.
  const W=512,H=256,pixels=new Float32Array(W*H*4);
  const boxes=[
    [.08,.65,.075,.15,3.2,5,11],[.27,.61,.009,.34,8,10,16],[.35,.78,.18,.034,6,7,10],
    [.47,.60,.11,.17,1,2,5],[.62,.62,.012,.25,9,13,22],[.675,.63,.004,.22,4,8,19],
    [.78,.785,.24,.032,9,10,12],[.919,.54,.034,.165,15,17,20],[.949,.54,.008,.165,9,10,15],
    [.56,.414,.47,.008,1.5,2.2,4.2],[.14,.458,.07,.013,9,4,2]];
  for(let j=0;j<H;j++)for(let i=0;i<W;i++){
    const u=i/W,v=j/H,index=(i+j*W)*4;
    const h=.028+.2*Math.pow(v,4);
    pixels.set([h*.36,h*.65,h,1],index);
    for(const [cx,cy,w,ht,r,g,b] of boxes){
      if(Math.abs(u-cx)<w/2&&Math.abs(v-cy)<ht/2){
        pixels[index]+=r;pixels[index+1]+=g;pixels[index+2]+=b;
      }
    }
  }
  const env=new T.DataTexture(pixels,W,H,T.RGBAFormat,T.FloatType);
  env.mapping=T.EquirectangularReflectionMapping;env.needsUpdate=true;
  const pmrem=new T.PMREMGenerator(renderer);
  scene.environment=pmrem.fromEquirectangular(env).texture;
  scene.environmentIntensity=.8;
  env.dispose();pmrem.dispose();
  scene.add(new T.HemisphereLight(0xd4e6ff,0x314673,.34));
  const sun=(color,power,x,y,z)=>{
    const light=new T.DirectionalLight(color,power);
    light.position.set(x,y,z);scene.add(light);return light;
  };
  const key=sun(0xfff9ed,1.45,-4,6,3);
  key.castShadow=true;key.shadow.mapSize.set(1024,1024);
  Object.assign(key.shadow.camera,{left:-4,right:4,top:5,bottom:-3,near:1,far:18});
  key.shadow.normalBias=.01;key.shadow.bias=-.0002;
  sun(0x3881ff,4.4,-5,1,-3);
  sun(0x92dfff,4.65,2.5,4,-3.25);
  sun(0x578aff,.24,3,.6,2.3);
}
function backdrop(scene){
  const p=group(scene);
  const background=texture(2048,1280,(c,w,h)=>{
    c.fillStyle='#050913';c.fillRect(0,0,w,h);
    spread(c,990,683,686,[[0,'#1a508e'],[.24,'#0b3061'],[.62,'#06162d'],[1,'#07102000']]);
    spread(c,777,345,426,[[0,'#487ee969'],[1,'#18396800']]);
    const y=847;
    c.fillStyle='#05132a70';c.fillRect(0,y,w,h-y);
    c.globalAlpha=.14;for(let i=-12;i<13;i++){
      const x=958+123*i;
      const gradient=c.createLinearGradient(x-13,0,x+51,0);
      gradient.addColorStop(0,'#000f2800');gradient.addColorStop(.28,'#00081562');gradient.addColorStop(.31,'#aec5ff22');gradient.addColorStop(.42,'#172c4a37');gradient.addColorStop(1,'#05122b00');
      c.fillStyle=gradient;c.fillRect(x-13,0,64,y);
      c.fillStyle='#9acfff13';c.fillRect(x+7,205,1.5,401);
      c.fillStyle='#5aacf430';c.fillRect(x-12,702,2,124);
      c.fillStyle='#1f36692b';c.fillRect(x,732,123,97);
    }
    c.globalAlpha=.95;c.save();c.translate(920,205);c.rotate(.72);
    for(let i=-9;i<15;i++){
      const x=i*122;
      let ramp=c.createLinearGradient(x,0,x+108,0);
      ramp.addColorStop(0,'#6ba9ff00');ramp.addColorStop(.5,'#508ef108');ramp.addColorStop(.67,'#96d4ff15');ramp.addColorStop(1,'#86ceff00');
      c.fillStyle=ramp;c.fillRect(x,-650,110,1450);
    }
    c.restore();
    c.globalAlpha=1;
    const glow=(x,y,r,color)=>{
      spread(c,x,y,r,[[0,color+'ed'],[.089,color+'72'],[.38,color+'22'],[1,color+'00']]);
    };
    c.save();c.globalCompositeOperation='lighter';
    spread(c,1098,315,390,[[0,'#3e89f075'],[.53,'#2d84ff24'],[1,'#0c47c400']]);
    c.save();c.translate(1140,111);c.rotate(.67);
    for(let i=0;i<135;i++){
      const v=i*8.34;
      const a=0.008+0.01*(Math.sin(i*5.745)+1);
      const ramp=c.createLinearGradient(v-550,-225,v-550,920);
      ramp.addColorStop(0,'rgba(155,207,255,'+a*2.7+')');ramp.addColorStop(.66,'rgba(56,139,250,'+a+')');ramp.addColorStop(1,'rgba(54,127,242,0)');
      c.fillStyle=ramp;c.fillRect(v-550,-225,22+14*Math.cos(v),1150);
    }
    c.restore();
    for(let i=0;i<38;i++){
      const x=285+i*37.78, y=740+50*Math.sin(i*3.4);
      glow(x,y,13+9*Math.sin(i*1.39),i%6===0?'#ec7a37':'#398de5');
    }
    c.restore();
    spread(c,1083,770,360,[[0,'#0c83e555'],[1,'#0a72ff00']]);
    c.fillStyle='#79b5ff50';
    for(let i=0;i<60;i++)c.fillRect(i*43,810,26,1);
  });
  const plane=new T.Mesh(new T.PlaneGeometry(21.2,13.25),new T.MeshBasicMaterial({map:background,toneMapped:false,fog:false}));
  plane.position.set(-.3,1.78,-6.7);p.add(plane);
  const radar=texture(1536,1536,(c,w,h)=>{
    c.translate(w/2,h/2);c.lineCap='butt';
    for(const [r,th,a,b,ink] of [[626,1,0,tau,'#6bc9ff42'],[665,2,.46,3.65,'#86cbff49'],[673,2,3.68,6.42,'#94dfff55'],[658,6,4.92,5.64,'#41aaff77'],[658,5,2.31,3.46,'#45baff63'],[661,6,5.75,6.13,'#c7f4ff99'],[609,1.5,.25,2.31,'#45bcff55'],[607,1.5,2.89,4.25,'#46c4ff66'],[734,1.5,0,tau,'#52baff3a']]){
      c.strokeStyle=ink;c.lineWidth=th;c.beginPath();c.arc(0,0,r,a,b);c.stroke();
    }
    for(let i=0;i<240;i++){
      c.rotate(tau/240);
      const major=i%10===0;
      c.fillStyle=major?'#ccf1ff99':'#87cafc66';
      c.fillRect(0,633,major?2.4:1.7,major?17:7);
      if(i%30===0){c.fillStyle='#a6dfffaa';c.fillRect(-2,705,4,50);c.fillRect(-12,733,25,2)}
    }
  });
  const dial=new T.Mesh(new T.PlaneGeometry(7.1,7.1),new T.MeshBasicMaterial({map:radar,transparent:true,blending:T.AdditiveBlending,depthWrite:false,toneMapped:false,fog:false,opacity:.49}));
  dial.position.set(-.54,1.84,-2.89);p.add(dial);
  return {update(t,azimuth){p.rotation.y=azimuth*.84;dial.rotation.z=.024*t-.37}};
}
function platform(scene){
  const matte=new T.MeshStandardMaterial({color:0x071225,roughness:.39,metalness:.64});
  const chrome=new T.MeshStandardMaterial({color:0x26436c,roughness:.28,metalness:.84});
  const stage=group(scene,0,-.043,0);
  const floorMap=texture(1536,1536,(ctx,w,h)=>{
    const c=w/2;ctx.translate(c,c);
    ctx.fillStyle='#132440';ctx.fillRect(-c,-c,w,h);
    for(let i=-18;i<=18;i++){
      ctx.fillStyle=i%5?'#36568c45':'#5687bf49';
      ctx.fillRect(-c,i*44,w,1);ctx.fillRect(i*44,-c,1,h);
    }
    for(let i=0;i<140;i++){
      ctx.fillStyle='rgba(101,148,219,'+(.02+.06*Math.sin(i*.28))+')';
      ctx.fillRect(-640,Math.sin(i*3.327)*420,1280,.88);
    }
  });
  const floor=new T.Mesh(new T.PlaneGeometry(25,25),new T.ShaderMaterial({
    uniforms:{grid:{value:floorMap}},transparent:true,depthWrite:false,
    vertexShader:'varying vec2 vUv;void main(){vUv=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader:`varying vec2 vUv;uniform sampler2D grid;
    void main(){
      vec2 p=(vUv-.5)*25.;
      vec3 color=texture2D(grid,vUv).rgb;
      float d=length(p);
      float coverage=smoothstep(-6.,-1.5,-p.y);
      float pool=exp(-abs(d-3.15)*2.5);
      vec3 rgb=vec3(.006,.019,.048)+color*.38+vec3(.016,.132,.28)*pool;
      gl_FragColor=vec4(rgb,coverage);
    }`
  }));
  floor.rotation.x=-Math.PI/2;floor.position.y=-.213;floor.receiveShadow=true;scene.add(floor);
  const light=c=>new T.MeshBasicMaterial({color:c,toneMapped:false});
  const cyan=light(0x2881d0),edge=light(0x5886ba),strip=light(0x30558d),white=light(0x9feaff);
  disc(stage,matte,0,-.078,0,3.125,.16,'y',3.08,144);
  disc(stage,chrome,0,.003,0,3.04,.024,'y',3.025,144);
  disc(stage,matte,0,.021,0,2.989,.032,'y',2.968,144);
  function hoop(r,width,m,angle=0,len=tau,h=.041){
    const a=new T.Mesh(new T.RingGeometry(r-width,r,200,1,angle,len),m);a.rotation.x=-Math.PI/2;a.position.y=h;stage.add(a);
  }
  hoop(3.107,.011,cyan,0,tau,-.003);hoop(2.987,.006,edge);
  hoop(2.861,.004,strip);hoop(2.795,.008,cyan);hoop(2.648,.003,strip);hoop(2.39,.003,strip);
  for(let i=0;i<16;i++)hoop(2.92,.021,i%4===2?white:strip,i*tau/16+.03,i%4===2?.23:.083);
  const halo=texture(1024,1024,(ctx,w)=>{
    spread(ctx,w/2,w/2,w/2,[[0,'#02091600'],[.54,'#0064ff00'],[.62,'#0964fd22'],[.671,'#0689e744'],[.682,'#79cbff55'],[.70,'#016bff22'],[.81,'#338aff00'],[1,'#010c2600']])
  });
  const lightRing=new T.Mesh(new T.PlaneGeometry(8.4,8.4),new T.MeshBasicMaterial({map:halo,transparent:true,blending:T.AdditiveBlending,depthWrite:false,toneMapped:false}));
  lightRing.rotation.x=-Math.PI/2;lightRing.position.y=.006;scene.add(lightRing);
  const ticks=new T.Object3D();
  const bar=new T.InstancedMesh(new T.BoxGeometry(.007,.001,.036),edge,240);
  for(let i=0;i<240;i++){
    const a=i*tau/240;
    ticks.position.set(2.739*Math.sin(a),.042,2.739*Math.cos(a));ticks.rotation.y=a;ticks.scale.z=i%10?1:1.96;
    ticks.updateMatrix();bar.setMatrixAt(i,ticks.matrix);
  }
  batch(stage);stage.add(bar);
  const soft=texture(256,256,(ctx,w)=>spread(ctx,w*.5,w*.5,w*.49,[[0,'#000000fa'],[.52,'#000000cd'],[.72,'#0000004a'],[1,'#00000000']]));
  for(const x of [-1.32,1.15]){
    const shadow=new T.Mesh(new T.PlaneGeometry(3.38,3.38),new T.MeshBasicMaterial({map:soft,transparent:true,depthWrite:false}));
    shadow.position.set(x,.001,0);shadow.rotation.x=-Math.PI/2;scene.add(shadow);
  }
}
export function stage(scene,renderer){
  scene.fog=new T.FogExp2(0x061125,.022);
  scene.background=new T.Color(0x060f21);
  lighting(scene,renderer);platform(scene);
  const back=backdrop(scene);
  const p=new Float32Array(1200);
  let seed=7;
  const rand=()=>((seed=Math.imul(seed,16807)>>>0)/4294967296);
  for(let i=0;i<p.length;i+=3){p[i]=rand()*13-6.5;p[i+1]=rand()*6-.3;p[i+2]=rand()*6-4.5}
  const gs=new T.BufferGeometry();gs.setAttribute('position',new T.BufferAttribute(p,3));
  const dust=new T.Points(gs,new T.PointsMaterial({color:0x9fc9ff,opacity:.39,size:.018,blending:T.AdditiveBlending,transparent:true,depthWrite:false}));
  scene.add(dust);
  return (time,angle)=>{
    back.update(time,angle);dust.rotation.y=time*.024;dust.position.y=.24*Math.sin(time*.435);
  };
}
