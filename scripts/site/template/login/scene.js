import * as T from 'three';
import {buildArm,buildFixture,point} from './robot.js';
import {stage} from './stage.js';
import {createWeld} from './weld.js';

async function start(){
  const canvas=document.getElementById('studio');
  const host=document.querySelector('.stage');
  const motion=matchMedia('(prefers-reduced-motion: reduce)');
  const ctx=canvas.getContext('webgl2',{alpha:false,antialias:true,powerPreference:'high-performance',depth:true,stencil:false});
  if(!ctx)return;
  const ext=ctx.getExtension('WEBGL_debug_renderer_info');
  const software=ext&&/swiftshader|llvmpipe|software/i.test(ctx.getParameter(ext.UNMASKED_RENDERER_WEBGL));
  const renderer=new T.WebGLRenderer({canvas,context:ctx,antialias:true});
  renderer.outputColorSpace=T.SRGBColorSpace;
  renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=1.01;
  renderer.shadowMap.enabled=!software||motion.matches;renderer.shadowMap.type=T.PCFSoftShadowMap;
  const loader=new T.TextureLoader();
  const [word,mark]=await Promise.all(['word','mark'].map(id=>loader.loadAsync(document.getElementById(id).src)));
  for(const m of [word,mark]){m.colorSpace=T.SRGBColorSpace;m.anisotropy=4}
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(31,1,.08,60);
  const studio=stage(scene,renderer),arm=buildArm(scene,word,mark),weld=createWeld(scene);
  buildFixture(scene);
  const pause=document.getElementById('play');
  const modes=Array.from(document.querySelectorAll('[data-shot]'));
  let frame=0,active=0,paused=motion.matches,visible=true,time=0,dt=0,last=0,drag=null,dirty=true;
  let az=0,el=0,mx=0,my=0,focus=0,stress=0,press=0;
  let current=point(0,0,0),yaw=.20,tilt=.215,dist=10.7;
  let wanted=point(),first=true,load=0,ratio=1,lastResize=0;
  const clamp=T.MathUtils.clamp;
  function resize(){
    const w=host.clientWidth,h=host.clientHeight;
    if(!w||!h)return;
    camera.aspect=w/h;
    const limit=software&&!motion.matches?.86:w<640?1.75:1.55;
    ratio=Math.min(devicePixelRatio,limit,Math.sqrt(1750000/(w*h)));
    renderer.setPixelRatio(ratio);renderer.setSize(w,h,false);
    camera.updateProjectionMatrix();lastResize=performance.now();
    dirty=true;first=true;request();
  }
  function render(now){
    frame=0;
    if(!visible||document.hidden)return;
    const maxfps=host.clientWidth<720?30:48;
    if(!dirty&&last&&now-last<1000/maxfps-1){request();return}
    const elapsed=last?(now-last)/1000:0;
    last=now;
    if(!paused&&elapsed>0&&elapsed<.4&&now-lastResize>1900){
      load=elapsed>.052?load+1:Math.max(0,load-1);
      if(load>14&&ratio>.72){
        ratio=Math.max(.71,ratio*.82);renderer.setPixelRatio(ratio);load=0;
      }
    }
    dt=paused?0:Math.min(software?.115:.063,elapsed);
    time+=dt;
    const blend=first||paused?1:1-Math.exp(-dt*3.5);
    focus+=((document.querySelector('input:focus')?1:0)-focus)*blend;
    stress+=((document.body.classList.contains('busy')?1:0)-stress)*blend;
    press+=((document.body.classList.contains('arrive')?1:0)-press)*blend;
    arm.update(time,focus,press);
    const {tip}=arm;
    const freeze=motion.matches;
    const drift=freeze?0:Math.sin(time*.255);
    let angle=.147+.148*drift,up=.197+.025*Math.sin(time*.32),rise=5.82,span=6.74;
    wanted.set(-.085,1.94,0);
    if(active===1){
      wanted.set(-.83,2.42,.10);angle=-.22+.21*drift;up=.079+.07*drift;rise=3.14;span=4.1;
    }else if(active===2){
      wanted.set(tip.x-.09,1.195,tip.z);angle=.33+.18*drift;up=.30+.06*drift;rise=2.10;span=2.73;
    }
    const distance=Math.max(rise,span/camera.aspect)/(2*Math.tan(T.MathUtils.degToRad(camera.fov*.5)));
    current.lerp(wanted,blend);
    yaw+=(angle+az+mx-yaw)*blend;
    tilt+=(clamp(up+el+my,-.018,.64)-tilt)*blend;
    dist+=(distance*(1-.016*focus-.035*stress-.087*press)-dist)*blend;
    const d=dist*Math.cos(tilt);
    camera.position.set(current.x+d*Math.sin(yaw),current.y+dist*Math.sin(tilt),current.z+d*Math.cos(yaw));
    camera.lookAt(current);
    studio(time,yaw);
    weld.update(time,tip,.97+.17*stress+.06*press);
    renderer.render(scene,camera);
    if(first)document.documentElement.classList.add('ready');
    first=false;dirty=false;
    if(!paused)request();
  }
  function request(){if(!frame&&visible&&!document.hidden)frame=requestAnimationFrame(render)}
  function setPlay(value){
    paused=!value;
    pause.setAttribute('aria-label',paused?'播放动画':'暂停动画');
    pause.title=paused?'播放动画':'暂停动画';
    pause.dataset.playing=String(value);
    document.documentElement.classList.toggle('paused',paused);
    if(!paused){last=0;request()}
  }
  pause.onclick=()=>setPlay(paused);
  modes.forEach((btn,i)=>btn.onclick=()=>{
    active=i;az=el=mx=my=0;
    modes.forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)));
    dirty=true;request();
  });
  motion.addEventListener('change',()=>setPlay(!motion.matches));
  host.onpointerdown=e=>{
    if(e.button||e.target!==canvas)return;
    drag=[e.clientX,e.clientY,az,el];canvas.setPointerCapture(e.pointerId);
    host.classList.add('dragging');
  };
  host.onpointermove=e=>{
    if(drag){
      az=clamp(drag[2]+(drag[0]-e.clientX)/host.clientWidth*1.6,-.68,.68);
      el=clamp(drag[3]+(e.clientY-drag[1])/host.clientHeight,-.17,.29);
      dirty=true;request();
    }else if(!paused&&!motion.matches&&e.pointerType==='mouse'){
      mx=(e.offsetX/host.clientWidth-.5)*.09;my=(e.offsetY/host.clientHeight-.5)*.048;
    }
  };
  canvas.onlostpointercapture=()=>{drag=null;host.classList.remove('dragging')};
  canvas.onpointerleave=()=>{if(!drag)mx=my=0};
  document.addEventListener('visibilitychange',()=>{last=0;if(!document.hidden&&!paused)request()});
  new IntersectionObserver(([e])=>{visible=e.isIntersecting;last=0;if(visible)request()}).observe(host);
  canvas.addEventListener('webglcontextlost',e=>{e.preventDefault();visible=false;document.documentElement.classList.remove('ready')});
  canvas.addEventListener('webglcontextrestored',()=>{visible=true;resize()});
  if(renderer.compileAsync&&ctx.getExtension('KHR_parallel_shader_compile'))await renderer.compileAsync(scene,camera);
  setPlay(!paused);resize();new ResizeObserver(resize).observe(host);
}
requestAnimationFrame(()=>setTimeout(()=>start().catch(()=>document.documentElement.classList.add('still')),0));
