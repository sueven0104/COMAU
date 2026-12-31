import * as T from 'three';
import {door, fender, hood} from './parts.js';
import {buildArm,buildFixture,point} from './robot.js';
import {stage} from './stage.js';
import {createWeld} from './weld.js';

// Both login scenes share one copy of Three.js. The welding scene requests
// its own WebGL context only on the first visit to the welding view.
window.quoteParts=[door,fender,hood];
window.quoteThree={
  WebGLRenderer:T.WebGLRenderer, Scene:T.Scene, PerspectiveCamera:T.PerspectiveCamera,
  BufferGeometry:T.BufferGeometry, BufferAttribute:T.BufferAttribute, Mesh:T.Mesh,
  ShaderMaterial:T.ShaderMaterial, DoubleSide:T.DoubleSide, Color:T.Color, Vector3:T.Vector3,
  Group:T.Group, LineSegments:T.LineSegments, LineBasicMaterial:T.LineBasicMaterial,
  AdditiveBlending:T.AdditiveBlending, SRGBColorSpace:T.SRGBColorSpace
};
let studioPromise;
window.createWeldStudio=()=>studioPromise??=start().catch(()=>null);

async function start(){
  const canvas=document.getElementById('studio');
  const host=canvas.closest('.stage');
  const motion=matchMedia('(prefers-reduced-motion: reduce), (forced-colors: active)');
  const ctx=canvas.getContext('webgl2',{alpha:true,antialias:true,powerPreference:'high-performance',depth:true,stencil:false});
  if(!ctx)return null;
  const ext=ctx.getExtension('WEBGL_debug_renderer_info');
  const software=ext&&/swiftshader|llvmpipe|software/i.test(ctx.getParameter(ext.UNMASKED_RENDERER_WEBGL));
  const renderer=new T.WebGLRenderer({canvas,context:ctx,alpha:true,antialias:true});
  renderer.setClearColor(0x000000,0);
  renderer.outputColorSpace=T.SRGBColorSpace;
  renderer.toneMapping=T.ACESFilmicToneMapping;renderer.toneMappingExposure=1.01;
  renderer.shadowMap.enabled=!software||motion.matches;renderer.shadowMap.type=T.PCFSoftShadowMap;
  const loader=new T.TextureLoader();
  const [word,mark]=await Promise.all(['word','mark'].map(id=>loader.loadAsync(document.getElementById(id).src)));
  for(const m of [word,mark]){m.colorSpace=T.SRGBColorSpace;m.anisotropy=4}
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(31,1,.08,60);
  stage(scene,renderer);
  const arm=buildArm(scene,word,mark),weld=createWeld(scene);
  buildFixture(scene);
  const modes=Array.from(document.querySelectorAll('[data-shot]'));
  let frame=0,active='wide',enabled=true,visible=true,lost=false,time=0,last=0,drag=null,dirty=true;
  let az=0,el=0,mx=0,my=0,focus=0,stress=0,press=0;
  let current=point(0,0,0),yaw=.20,tilt=.215,dist=10.7;
  let wanted=point(),first=true,load=0,ratio=1,lastResize=0;
  const clamp=T.MathUtils.clamp;
  const canRender=()=>enabled&&visible&&!lost&&!document.hidden;
  function request(){
    if(!frame&&canRender())frame=requestAnimationFrame(render);
  }
  function sync(){
    if(frame)cancelAnimationFrame(frame);
    frame=0;last=0;dirty=true;
    if(!canRender()){
      drag=null;
      host.classList.remove('dragging');
      return;
    }
    request();
  }
  function resize(){
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if(!w||!h||lost||!enabled)return;
    camera.aspect=w/h;
    const limit=software&&!motion.matches?.86:w<640?1.75:1.55;
    ratio=Math.min(devicePixelRatio,limit,Math.sqrt(1750000/(w*h)));
    renderer.setPixelRatio(ratio);renderer.setSize(w,h,false);
    camera.updateProjectionMatrix();lastResize=performance.now();
    dirty=true;first=true;request();
  }
  function render(now){
    frame=0;
    if(!canRender()||!canvas.clientWidth||!canvas.clientHeight)return;
    const maxfps=canvas.clientWidth<720?30:48;
    if(!dirty&&last&&now-last<1000/maxfps-1){request();return}
    const elapsed=last?(now-last)/1000:0;
    last=now;
    const freeze=motion.matches;
    if(!freeze&&elapsed>0&&elapsed<.4&&now-lastResize>1900){
      load=elapsed>.052?load+1:Math.max(0,load-1);
      if(load>14&&ratio>.72){
        ratio=Math.max(.71,ratio*.82);renderer.setPixelRatio(ratio);load=0;
      }
    }
    const dt=freeze?0:Math.min(software?.115:.063,elapsed);
    time+=dt;
    const blend=first||freeze?1:1-Math.exp(-dt*3.5);
    focus+=((document.querySelector('input:focus')?1:0)-focus)*blend;
    stress+=((document.body.classList.contains('busy')?1:0)-stress)*blend;
    press+=((document.body.classList.contains('entering')?1:0)-press)*blend;
    arm.update(time,focus,document.documentElement.dataset.theme==='light'?1:0);
    const {tip}=arm;
    // Orbit, pan and dolly share the simulation clock. Offscreen time never
    // advances the camera relative to the moving tool or the cooling seam.
    const drift=Math.sin(time*.186),dolly=Math.sin(time*.217);
    let angle=.147+.18*drift,up=.128+.021*Math.sin(time*.23),rise=5.97,span=6.74;
    wanted.set(-.085+.065*dolly,1.61+.035*Math.sin(time*.21),0);
    if(active==='arm'){
      wanted.set(-.83+.08*dolly,2.42,.10);angle=-.22+.21*drift;up=.079+.07*drift;rise=3.14;span=4.1;
    }else if(active==='weld'){
      wanted.set(tip.x-.09,1.195,tip.z);angle=.33+.18*drift;up=.30+.06*drift;rise=2.10;span=2.73;
    }
    const distance=Math.max(rise,span/camera.aspect)/(2*Math.tan(T.MathUtils.degToRad(camera.fov*.5)));
    current.lerp(wanted,blend);
    yaw+=(angle+az+mx-yaw)*blend;
    tilt+=(clamp(up+el+my,-.018,.64)-tilt)*blend;
    dist+=(distance*(1-.037*dolly-.016*focus-.035*stress-.087*press)-dist)*blend;
    const d=dist*Math.cos(tilt);
    camera.position.set(current.x+d*Math.sin(yaw),current.y+dist*Math.sin(tilt),current.z+d*Math.cos(yaw));
    camera.lookAt(current);
    weld.update(time,tip,.97+.17*stress+.06*press);
    renderer.render(scene,camera);
    if(first)document.documentElement.classList.add('ready');
    first=false;dirty=false;
    if(!freeze)request();
  }
  if(renderer.compileAsync&&ctx.getExtension('KHR_parallel_shader_compile'))await renderer.compileAsync(scene,camera);
  modes.forEach(btn=>btn.addEventListener('click',()=>{
    active=btn.dataset.shot;az=el=mx=my=0;
    modes.forEach(b=>b.setAttribute('aria-pressed',String(b===btn)));
    dirty=true;request();
  }));
  motion.addEventListener('change',sync);
  window.addEventListener('qi-theme-change',sync);
  canvas.addEventListener('pointerdown',e=>{
    if(!enabled||e.button||!e.isPrimary)return;
    drag=[e.clientX,e.clientY,az,el];canvas.setPointerCapture(e.pointerId);
    host.classList.add('dragging');
  });
  canvas.addEventListener('pointermove',e=>{
    if(!enabled||!e.isPrimary)return;
    if(drag){
      az=clamp(drag[2]+(drag[0]-e.clientX)/canvas.clientWidth*1.6,-.68,.68);
      el=clamp(drag[3]+(e.clientY-drag[1])/canvas.clientHeight,-.17,.29);
      dirty=true;request();
    }else if(!motion.matches&&e.pointerType==='mouse'){
      mx=(e.offsetX/canvas.clientWidth-.5)*.09;my=(e.offsetY/canvas.clientHeight-.5)*.048;
    }
  });
  canvas.addEventListener('lostpointercapture',()=>{drag=null;host.classList.remove('dragging')});
  canvas.addEventListener('pointerleave',()=>{if(!drag)mx=my=0});
  document.addEventListener('visibilitychange',sync);
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;sync()}).observe(canvas);
  canvas.addEventListener('webglcontextlost',e=>{
    e.preventDefault();lost=true;sync();document.documentElement.classList.remove('ready');
  });
  canvas.addEventListener('webglcontextrestored',()=>{lost=false;resize()});
  resize();
  new ResizeObserver(resize).observe(canvas);
  return {
    pause(){enabled=false;sync()},
    resume(){if(!enabled){enabled=true;resize();sync()}}
  };
}
