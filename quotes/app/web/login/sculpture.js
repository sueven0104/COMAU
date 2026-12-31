// Each part is built once from machined surfaces. The solid renderer, the
// contour transition and the non-WebGL fallback all share that geometry.
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const model = $('#model'), wire = $('#wire'), stage = $('.stage');
  const choices = [...document.querySelectorAll('[data-index]')];
  const settings = matchMedia('(prefers-reduced-motion: reduce), (forced-colors: active)');
  const {sin,cos,PI} = Math;
  const subjects = [
    ['前车门','Front door'],
    ['前翼子板','Front fender'],
    ['发动机舱盖','Hood'],
    ['焊接工位','Robotic welding']
  ];
  const light = () => document.documentElement.dataset.theme === 'light';
  let current = 0, next = 0, start = 0, elapsed = 0, frame = 0, last = 0;
  let drag, yaw = 0, pitch = 0, visible = true, leaving = false, studio;
  const easing = n => n*n*(3-2*n);
  const clamp = n => Math.max(0,Math.min(1,n));
  const cache = [];

  function geometry(id) {
    if (cache[id]) return cache[id];
    const xyz=[], uv=[], finish=[], triangles=[], curves=[];
    window.quoteParts[id]((rows,cols,point,{grid=[16,4],tone=0,detail=false}={})=>{
      const start=xyz.length/3, stride=cols+1;
      const index=(i,j)=>start+i*stride+j;
      for(let i=0;i<=rows;i++) for(let j=0;j<=cols;j++){
        const u=i/rows, v=j/cols;
        xyz.push(...point(u,v));
        uv.push(u,v);
        finish.push(grid[0],grid[1],tone);
        if(i===rows||j===cols)continue;
        const k=index(i,j);
        triangles.push(k,k+1,k+stride,k+1,k+stride+1,k+stride);
      }
      // Use actual panel edges and sections, without every hidden fastener.
      if(detail)return;
      const trace=(count,sample)=>{
        const line=new Float32Array(3*(count+1));
        for(let i=0;i<=count;i++){
          const k=sample(i)*3;
          line[3*i]=xyz[k];line[3*i+1]=xyz[k+1];line[3*i+2]=xyz[k+2];
        }
        curves.push(line);
      };
      const across=Math.min(4,cols), around=Math.min(rows,rows>80?24:6);
      for(let i=0;i<=across;i++)trace(rows,k=>index(k,Math.round(i*cols/across)));
      for(let i=0;i<around;i++)trace(cols,k=>index(Math.round(i*rows/around),k));
    });
    return cache[id]={xyz:Float32Array.from(xyz),uv:Float32Array.from(uv),
      finish:Float32Array.from(finish),triangles,curves};
  }

  function makeModel(T) {
    const context=model.getContext('webgl2',{alpha:true,antialias:true,powerPreference:'low-power'});
    if(!context || !T)return;
    const renderer=new T.WebGLRenderer({canvas:model,context,alpha:true,antialias:true});
    const scene=new T.Scene(), camera=new T.PerspectiveCamera(40,1,.1,50);
    camera.position.z=11.3;
    const surfaces=[];
    function mesh(id) {
      const data=geometry(id);
      const shape=new T.BufferGeometry();
      shape.setAttribute('position',new T.BufferAttribute(data.xyz,3));
      shape.setAttribute('uv',new T.BufferAttribute(data.uv,2));
      shape.setAttribute('finish',new T.BufferAttribute(data.finish,3));
      shape.setIndex(data.triangles);
      shape.computeVertexNormals();
      const item=new T.Mesh(shape,material);
      scene.add(item);
      return surfaces[id]=item;
    }
    const uniforms={time:{value:0},pale:{value:0},fit:{value:new T.Vector3()}};
    const material=new T.ShaderMaterial({
      side:T.DoubleSide,uniforms,
      vertexShader:`
        attribute vec3 finish;
        uniform vec3 fit;
        varying vec3 norm, eye, cut;
        varying vec2 st;
        void main(){
          vec4 P = modelViewMatrix * vec4(position,1.);
          eye = -P.xyz; norm = normalMatrix * normal; st = uv; cut = finish;
          gl_Position = projectionMatrix * P;
          gl_Position.xy = (gl_Position.xy-fit.xy*gl_Position.w)*fit.z;
        }`,
      fragmentShader:`
        varying vec3 norm, eye, cut;
        varying vec2 st;
        uniform float time, pale;
        float band(float x){
          float w = max(.0001,fwidth(x));
          return (1.-smoothstep(0.,w,abs(fract(x+.5)-.5)))*(1.-smoothstep(.23,.65,w));
        }
        void main(){
          vec3 n = normalize(norm), v = normalize(eye);
          if(dot(n,v)<0.) n=-n;
          vec3 r = reflect(-v,n);
          float rim = pow(1.-clamp(dot(n,v),0.,1.),2.4);
          float sky = smoothstep(-.92,.92,n.y-.42*n.x);
          float blue = .5+.5*sin(1.33*eye.x+1.15*eye.y+.72*r.x+.32*time);
          vec3 shadow = mix(vec3(.094,.085,.29),vec3(.02,.15,.42),blue);
          vec3 base = mix(vec3(.49,.33,.94),vec3(.12,.58,.96),blue);
          vec3 c = mix(shadow,base,.15+sky*.7);
          float stripe = r.y - .36*r.x + .09*sin(r.z*5.+time*.34);
          float spot = exp(-7.*pow(abs(stripe-.43),2.))*.58 + exp(-350.*pow(abs(stripe-.56),2.))*.41;
          spot += exp(-130.*pow(abs(stripe+.66),2.))*.64 + .4*pow(abs(r.x),12.);
          c = mix(c,mix(vec3(.88,.86,1.),vec3(.72,.98,1.),blue),min(1.,spot));
          c += vec3(.1,.12,.22)*sin(stripe*8.+.4)*.54 + rim*vec3(.32,.47,.58);
          if(cut.z>2.5) c *= vec3(1.04,.73,1.);
          else if(cut.z>1.5) c = mix(c,vec3(.84,.92,1.),.46);
          else if(cut.z>.5) c *= vec3(.35,.39,.55);
          c *= clamp(1.18-(eye.z-10.)*.19,.42,1.02);
          vec2 grid = st * cut.xy;
          vec2 mask = step(vec2(1.5),cut.xy);
          c *= 1.-.29*mask.y*band(grid.y)-.21*mask.x*band(grid.x);
          c += vec3(.52,.81,.98)*(.36*mask.y*band(grid.y-.12)+.25*mask.x*band(grid.x-.12));
          c += vec3(.18,.28,.33)*pow(.5+.5*cos(eye.y*1.8-eye.x*.72-time*.57),24.)*max(0.,n.z);
          c = mix(c,c*vec3(.82,.85,.98),pale);
          gl_FragColor=vec4(c,1.);
        }`
    });
    return {
      resize(w,h,ratio){
        renderer.setPixelRatio(ratio);
        renderer.setSize(w,h,false);
        camera.aspect=w/h;camera.updateProjectionMatrix();
      },
      draw(id,pose,fit){
        const item=surfaces[id]||mesh(id);
        surfaces.forEach(m=>m.visible=m===item);
        uniforms.fit.value.set(...fit);
        item.rotation.set(...pose,'YXZ');
        uniforms.time.value=elapsed;
        uniforms.pale.value=Number(light());
        renderer.render(scene,camera);
      }
    };
  }

  const ctx=wire.getContext('2d');
  let gpu;
  try { gpu=makeModel(window.quoteThree); } catch {}
  model.addEventListener('webglcontextlost',()=>{gpu=null;model.hidden=true;resize();});

  function attitude(id) {
    const drift=.12*sin(elapsed*.34);
    if(id===2)return [pitch-.59+drift,yaw-.21+.36*sin(elapsed*.33),.048];
    if(id===1)return [pitch+.24+drift,yaw-.35+.34*sin(elapsed*.34),-.125];
    return [pitch+.17+drift,yaw-.34+.32*sin(elapsed*.31),.012];
  }

  // Fit the projected silhouette, not its bounding sphere. A thin panel
  // viewed from a slant still fills the dial without cropping either end.
  const focal=1/Math.tan(PI/9);
  function framePanel(id,[x,y,z]) {
    const sx=sin(x),cx=cos(x),sy=sin(y),cy=cos(y),sz=sin(z),cz=cos(z);
    const aspect=wire.width/wire.height, vertices=geometry(id).xyz;
    let l=Infinity,r=-Infinity,bottom=Infinity,top=-Infinity;
    for(let i=0;i<vertices.length;i+=3) {
      const X=vertices[i],Y=vertices[i+1],Z=vertices[i+2];
      const a=X*cz-Y*sz,b=X*sz+Y*cz,c=b*sx+Z*cx;
      const p=focal/(11.3+a*sy-c*cy);
      const px=(a*cy+c*sy)*p/aspect,py=(b*cx-Z*sx)*p;
      l=Math.min(l,px);r=Math.max(r,px);bottom=Math.min(bottom,py);top=Math.max(top,py);
    }
    return [(l+r)/2,(top+bottom)/2,Math.min(1.94,1.82/(r-l),1.79/(top-bottom))];
  }

  // A shared set of rotating guide rings bridges dissimilar topologies.
  // Both ends are sampled from the actual geometry in its current pose.
  function contours(id,pose,fit,amount,opacity) {
    if(!ctx)return;
    const [x,y,z]=pose, w=wire.width,h=wire.height;
    const sx=sin(x),cx=cos(x),sy=sin(y),cy=cos(y),sz=sin(z),cz=cos(z);
    const curves=geometry(id).curves;
    const gradient=ctx.createLinearGradient(0,0,w,h);
    const palette=light()?['#241785','#1273cb','#3b2998']:['#ad9bff','#80ecff','#9aa8ff'];
    palette.forEach((color,i)=>gradient.addColorStop(i/2,color));
    ctx.strokeStyle=gradient;
    const alpha=opacity*(light()?.51:.59);
    ctx.lineWidth=Math.max(1,w/810);
    // Once the model has dissolved, render the same number of guide arcs
    // on either side of the midpoint, independent of mesh density.
    for(let i=0;i<curves.length;i++){
      ctx.globalAlpha=alpha*(i<96?1:1-amount);
      const curve=curves[i];
      const last=curve.length/3-1;
      const n=amount>0?Math.max(last,28):last;
      const angle=i*2.399963+elapsed*.73;
      const radius=2.05+1.05*sin(6*angle);
      ctx.beginPath();
      for(let j=0;j<=n;j++){
        const t=j/n*last, k=Math.min(last-1,Math.floor(t))*3;
        const f=t-k/3;
        const X=curve[k]+(curve[k+3]-curve[k])*f;
        const Y=curve[k+1]+(curve[k+4]-curve[k+1])*f;
        const Z=curve[k+2]+(curve[k+5]-curve[k+2])*f;
        const a=X*cz-Y*sz, b=X*sz+Y*cz;
        const c=b*sx+Z*cx;
        const theta=angle+2.1*j/n;
        const scale=h*.5*focal/(11.3+a*sy-c*cy);
        const px=(scale*(a*cy+c*sy)-w*.5*fit[0])*fit[2];
        const py=(scale*(b*cx-Z*sx)-h*.5*fit[1])*fit[2];
        const ring=amount*radius*h*.125;
        ctx.lineTo(w*.5+(1-amount)*px+ring*cos(theta),h*.5-(1-amount)*py-ring*sin(theta));
      }
      ctx.stroke();
    }
  }
  function label(id) {
    const [name,english] = subjects[id];
    $('#name').textContent=name;
    $('#english').textContent=english;
    choices.forEach((button,n)=>{
      button.title=subjects[n][0];
      button.setAttribute('aria-pressed',String(n===id));
    });
  }
  function select(id) {
    if (id===3) {
      cancelAnimationFrame(frame);frame=0;
      current=next=3;
      label(id);
      stage.hidden=false;
      model.hidden=wire.hidden=true;
      if (!window.createWeldStudio) return;
      window.createWeldStudio().then(result=>{
        studio=result;
        if(!result)return;
        $('.shots').hidden=false;
        if (current!==3 || leaving) result.pause(); else result.resume();
      }).catch(()=>{});
      return;
    }
    if (current===3) {
      last=0;
      studio?.pause();
      stage.hidden=true;
      model.hidden=!gpu;
      wire.hidden=false;
    }
    current=Number(choices.find(button=>button.getAttribute('aria-pressed')==='true').dataset.index);
    if(current===3)current=id;
    start=elapsed;
    next=id;
    if(settings.matches)current=id;
    paint();
    request();
  }
  function paint() {
    const auto=current===next;
    const t=settings.matches||drag?0:clamp(auto?(elapsed-start-15)/4:(elapsed-start)/1.25);
    const target=auto?(current+1)%3:next;
    const id=t<.5?current:target;
    const pose=attitude(id),fit=framePanel(id,pose);
    const blend=easing(clamp(Math.min(t,1-t)*4));
    if(choices[id].getAttribute('aria-pressed')!=='true')label(id);
    const opacity=1-blend;
    model.style.opacity=String(opacity);
    if(gpu && opacity>0)gpu.draw(id,pose,fit);
    ctx?.clearRect(0,0,wire.width,wire.height);
    if(blend>0 || !gpu)contours(id,pose,fit,easing(clamp(1-Math.abs(t-.5)*2.8)),gpu?blend:1);
    if(t===1){current=next=target;start=elapsed;}
  }
  function tick(now) {
    frame=0;
    if(!visible || document.hidden || leaving || current===3)return;
    if(last && now-last<31){request();return;}
    if(last && !settings.matches)elapsed+=Math.min(.12,(now-last)/1000);
    last=now;
    paint();
    request();
  }
  function request() {
    if(!frame && !leaving && current!==3 && !settings.matches && visible && !document.hidden)frame=requestAnimationFrame(tick);
  }
  function resize() {
    const {clientWidth:w,clientHeight:h}=$('.drawing');
    if (!w||!h)return;
    const ratio=Math.min(devicePixelRatio,2,Math.sqrt(1450000/(w*h)));
    wire.width=w*ratio;wire.height=h*ratio;
    gpu?.resize(w,h,ratio);
    if(current!==3)paint();
    request();
  }
  choices.forEach((button,i)=>button.onclick=()=>select(i));
  wire.onpointerdown=e=>{
    if(e.button || current!==next || (!settings.matches && elapsed-start>=15))return;
    drag=[e.clientX,e.clientY,yaw,pitch];
    wire.setPointerCapture(e.pointerId);
    start=elapsed;
  };
  wire.onpointermove=e=>{
    if (!drag)return;
    yaw=drag[2]+(e.clientX-drag[0])*.008;
    pitch=drag[3]+(e.clientY-drag[1])*.008;
    if(settings.matches)paint();
  };
  wire.onlostpointercapture=()=>{drag=null;start=elapsed;};
  document.addEventListener('visibilitychange',()=>{last=0;request();});
  window.addEventListener('qi-theme-change',()=>{if(current!==3)paint();});
  window.addEventListener('qi-enter',()=>{leaving=true;cancelAnimationFrame(frame);studio?.pause();});
  settings.addEventListener('change',()=>{if(current!==3)select(next);});
  new ResizeObserver(resize).observe($('.drawing'));
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;last=0;request();}).observe($('.gallery'));
  label(0);resize();
})();
