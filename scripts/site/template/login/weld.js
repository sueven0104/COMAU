import * as T from 'three';

// Dimensions are in scene units. Time is supplied by the caller, including pause.
export function createWeld(scene) {
  const rig = new T.Group();
  rig.name = 'Welding arc';
  scene.add(rig);
  const clock = {value:0}, strength = {value:1};
  const glow = new T.PointLight(0x92ceff, 0.78, 2.35, 1.85);
  glow.name = 'Arc reflection';
  rig.add(glow);

  // Emissive sprites need *per-pixel* coverage on the transparent CAD
  // backdrop. Constant alpha would put opaque rectangles around the arc.
  const emission={
    blending:T.CustomBlending,blendSrc:T.OneFactor,blendDst:T.OneFactor,
    blendSrcAlpha:T.OneFactor,blendDstAlpha:T.OneMinusSrcAlphaFactor
  };
  const radiance=`
    vec4 emitLight(vec3 rgb,float energy){
      vec3 rgbLight=rgb*energy;
      return vec4(rgbLight,clamp(max(max(rgbLight.r,rgbLight.g),rgbLight.b),0.,1.));
    }`;
  // A view-facing plane with world-space dimensions. Depth testing lets the
  // workpiece and the torch interrupt the light and the drifting plume.
  function screenFX(name,w,h,dy,dz,order,light,fragmentShader) {
    const material = new T.ShaderMaterial({
      uniforms:{uTime:clock,uPower:strength,uOffset:{value:new T.Vector2(dy,dz)}},
      transparent:true, depthWrite:false, ...light, toneMapped:false,
      vertexShader:`
        uniform vec2 uOffset;
        varying vec2 vUv;
        void main(){
          vec4 p=modelViewMatrix*vec4(0.,0.,0.,1.);
          p.xy+=position.xy;
          p.yz+=uOffset;
          vUv=uv;
          gl_Position=projectionMatrix*p;
        }`,
      fragmentShader:`
        uniform float uTime, uPower;
        varying vec2 vUv;
        `+radiance+fragmentShader
    });
    const mesh=new T.Mesh(new T.PlaneGeometry(w,h),material);
    mesh.name=name;
    mesh.frustumCulled=false;
    mesh.renderOrder=order;
    rig.add(mesh);
    return mesh;
  }

  const arc=screenFX('Electric arc',1.95,1.95,0.008,0.036,44,emission,`
    void main(){
      vec2 p=vUv-.5;
      float d=length(p*vec2(1.,1.06));
      float inner=exp(-1150.*d*d);
      float weld=exp(-310.*d*d);
      float aura=exp(-11.5*d)*(1.-smoothstep(.34,.50,d));
      vec3 c=vec3(1.0,.99,.94)*inner*1.70+
             vec3(.17,.57,1.0)*weld*.91+
             vec3(.08,.36,1.)*aura*.86;
      gl_FragColor=emitLight(c,uPower);
    }`);
  const flare=screenFX('Lens streak',3.29,.29,.01,.048,45,emission,`
    void main(){
      vec2 p=abs(vUv*2.-1.);
      float taper=exp(-2.7*p.x)*(1.-smoothstep(.69,1.,p.x));
      float streak=exp(-23.*p.y)*.80+exp(-6.*p.y)*.17;
      gl_FragColor=emitLight(vec3(.38,.69,1.)*streak*taper,uPower*1.11);
    }`);
  const smoke=screenFX('Cooling vapour',1.35,1.47,.735,-.035,40,{},`
    float hash(vec2 p){
      vec3 p3=fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));
      p3+=dot(p3,p3.yzx+33.33);
      return fract((p3.x+p3.y)*p3.z);
    }
    float noise(vec2 p){
      vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
      return mix(mix(hash(i),hash(i+vec2(1.,0.)),f.x),
                 mix(hash(i+vec2(0.,1.)),hash(i+vec2(1.)),f.x),f.y);
    }
    float fog(vec2 p){
      mat2 r=mat2(1.65,1.28,-1.28,1.65);
      float n=.54*noise(p);p=r*p+15.;
      n+=.27*noise(p);p=r*p+15.;
      n+=.13*noise(p);p=r*p+15.;
      return n+.06*noise(p);
    }
    void main(){
      float h=vUv.y;
      float x=vUv.x-.5;
      vec2 flow=vec2(x*4.4,h*3.35-uTime*1.08);
      float swirl=fog(flow+vec2(0.,uTime*.22));
      float bend=.055*sin(7.*h-uTime*.82)+.045*sin(12.*h-uTime*1.36);
      float axis=x+h*(.135+bend)+(swirl-.5)*(.07+.32*h);
      float width=.029+.20*h;
      float w=axis/width;
      float body=exp(-w*w*1.36);
      float billow=fog(flow*1.88+vec2(swirl*3.8,-.7*swirl));
      float density=body*(.23+1.07*smoothstep(.27,.76,billow));
      float edge=(1.-smoothstep(.34,.50,abs(x)));
      float mask=smoothstep(.005,.106,h)*(1.-smoothstep(.20,1.,h));
      vec3 color=mix(vec3(.45,.71,1.),vec3(.57,.64,.76),smoothstep(.03,.55,h));
      gl_FragColor=vec4(color,density*edge*mask*.238*uPower);
    }`);

  // Instanced tapered ribbons give sub-pixel sparks a soft corona and a bright
  // leading bead. The shutter spans different durations for different droplets.
  const count=282;
  const geometry=new T.InstancedBufferGeometry();
  geometry.setAttribute('position',new T.Float32BufferAttribute([
    0,-1,0, 0,1,0, 1,-1,0, 1,1,0
  ],3));
  geometry.setIndex([0,2,1,2,3,1]);
  const buffer=name=>{
    const attribute=new T.InstancedBufferAttribute(new Float32Array(count*4),4);
    attribute.setUsage(T.DynamicDrawUsage);
    geometry.setAttribute(name,attribute);
    return attribute;
  };
  const heads=buffer('head'), tails=buffer('tail');
  const sparkMaterial=new T.ShaderMaterial({
    side:T.DoubleSide,transparent:true,depthWrite:false,...emission,
    toneMapped:false,forceSinglePass:true,
    vertexShader:`
      attribute vec4 head,tail;
      varying vec2 coords;
      varying float energy;
      varying float aspect;
      void main(){
        vec3 a=(modelViewMatrix*vec4(tail.xyz,1.)).xyz;
        vec3 b=(modelViewMatrix*vec4(head.xyz,1.)).xyz;
        vec2 axis=b.xy-a.xy;
        float len=max(length(axis),.0001);
        vec2 dir=axis/len;
        vec2 perp=vec2(-dir.y,dir.x);
        float w=head.w;
        float along=position.x;
        vec3 p=mix(a,b,along);
        p.xy+=w*(perp*position.y+dir*(2.*along-1.)*.40);
        aspect=len/w;
        coords=vec2(along*(aspect+.80)-.40,position.y);
        energy=tail.w;
        gl_Position=projectionMatrix*vec4(p,1.);
      }`,
    fragmentShader:radiance+`
      varying vec2 coords;
      varying float energy;
      varying float aspect;
      void main(){
        float u=clamp(coords.x/max(aspect,.001),0.,1.);
        float dx=max(0.,max(-coords.x,coords.x-aspect));
        float d=dot(vec2(dx,coords.y),vec2(dx,coords.y));
        float taper=.36+.64*u;
        float fil=exp(-30.*d/(taper*taper));
        float halo=exp(-4.6*d);
        float bead=exp(-10.*pow(abs(coords.x-aspect),2.)-16.*coords.y*coords.y);
        vec3 amber=mix(vec3(1.,.147,.025),vec3(1.,.48,.115),u);
        vec3 c=amber*(fil*1.5+.23*halo)*(.13+.87*u)+vec3(1.,.87,.46)*bead*.94;
        gl_FragColor=emitLight(c,energy);
      }`
  });
  const sparks=new T.Mesh(geometry,sparkMaterial);
  sparks.name='Molten metal';
  sparks.frustumCulled=false;
  sparks.renderOrder=42;
  rig.add(sparks);

  // Retain the physical time the torch last touched each point of the joint.
  // The recent section stays amber briefly after the arc moves on.
  const segments=360;
  const seamGeometry=new T.RingGeometry(.67,.741,segments,1);
  const heat= new T.BufferAttribute(new Float32Array((segments+1)*2).fill(-10),1);
  seamGeometry.setAttribute('heat',heat);
  const seam=new T.Mesh(seamGeometry,new T.ShaderMaterial({
    uniforms:{uTime:clock},...emission,transparent:true,depthWrite:false,
    vertexShader:`
      attribute float heat;
      varying float when;
      varying float band;
      void main(){when=heat;band=length(position.xy);
      gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader:radiance+`
      uniform float uTime;varying float when;varying float band;
      void main(){
        float age=max(0.,uTime-when);
        float d=abs(band-.704);
        float fade=exp(-age*2.2);
        vec3 rgb=vec3(1.,.07+.56*fade,.035+.08*fade);
        gl_FragColor=emitLight(rgb,(exp(-d*137.)*1.75+.42*exp(-d*53.))*fade);
      }`
  }));
  seam.rotation.x=-Math.PI/2;seam.position.set(1.15,.924,0);seam.renderOrder=38;rig.add(seam);
  let prior=null;
  function trail(t,tip){
    const i=Math.round((1-Math.atan2(tip.z,tip.x-1.15)/(Math.PI*2))*segments);
    if(prior==null)prior=i+15;
    const step=i<prior?-1:1;
    for(let j=prior;j!==i+step;j+=step){
      const t0=t-Math.abs(i-j)*.031;
      heat.setX(j,t0);heat.setX(j+segments+1,t0);
    }
    prior=i;heat.needsUpdate=true;
  }
  let seed=31709;
  function rand(){
    seed=(Math.imul(seed,1664525)+1013904223)>>>0;
    return seed/4294967296;
  }
  const particles=Array.from({length:count},(_,i)=>({
    i,phase:rand(),period:.46+rand()*.54,cycle:-Infinity,
    x:0,y:0,z:0,vx:0,vy:0,vz:0,life:0,exposure:0,drag:0,width:0,energy:0
  }));
  let lastTime=NaN;
  const lastTip=new T.Vector3();
  const gravity=9.81;
  function launch(s,cycle,t,age,dt,tip,activity) {
    // Regenerate only at birth. A moving torch never drags existing sparks.
    seed=(Math.imul(s.i+641,2654435761)^Math.imul(cycle+27,2246822519))>>>0;
    rand();rand();
    const f=dt>0&&dt<.10?Math.min(1,age/dt):0;
    s.cycle=cycle;
    s.x=tip.x+(lastTip.x-tip.x)*f+(rand()-.5)*.038;
    s.y=tip.y+.018+rand()*.023;
    s.z=tip.z+(lastTip.z-tip.z)*f+(rand()-.5)*.038;
    // Two side-biased fans with a small out-of-plane component.
    const right=rand()<.56, long=rand()<.28;
    const phi=(right?-.30:Math.PI-.30)+(rand()-.5)*(rand()<.77?1.33:3.8)
              +.14*Math.sin((t-age)*2.9);
    const speed=long?3.55+rand()*2.1:1.10+rand()*3.0;
    const angle=.12+Math.pow(rand(),1.27)*1.18;
    s.vx=Math.cos(phi)*Math.cos(angle)*speed;
    s.vz=Math.sin(phi)*Math.cos(angle)*speed;
    s.vy=.31+Math.sin(angle)*speed*.94;
    s.life=Math.min(.95*s.period,long?.40+rand()*.24:.105+rand()*.31);
    s.exposure=long?.037+rand()*.034:.020+rand()*.041;
    s.drag=long?.67+rand()*.45:1.1+rand()*1.35;
    s.width=.015+rand()*.013;
    s.energy=activity*(.96+rand()*.66)*(long?1.05:.85);
  }
  function update(t,tip,activity=1) {
    const power=Math.min(1.2,Math.max(0,activity));
    const dt=t-lastTime;
    const reset=!(dt>=0&&dt<.54);
    // Smooth modest variation, never stochastic full-frame flashes.
    const pulse=1+.047*Math.sin(t*12.6)+.023*Math.sin(t*21.4+2);
    clock.value=t;
    trail(t,tip);
    strength.value=power*pulse;
    for(const obj of [arc,flare,smoke])obj.position.copy(tip);
    glow.position.copy(tip);
    glow.position.y+=.123;
    glow.position.z+=.075;
    glow.intensity=1.04*power*pulse;
    let live=0;
    for(let i=0;i<count;i++){
      const s=particles[i];
      const phase=t/s.period+s.phase;
      const cycle=Math.floor(phase);
      const a=(phase-cycle)*s.period;
      if(reset||s.cycle!==cycle)launch(s,cycle,t,a,dt,tip,power);
      if(a>=s.life||a<.001||s.energy<=.001)continue;
      const b=Math.max(0,a-s.exposure);
      const k=s.drag;
      // Exact solution for dv/dt = g - k*v, for both shutter endpoints.
      const fa=(1-Math.exp(-k*a))/k,fb=(1-Math.exp(-k*b))/k;
      const y=s.y+(s.vy+gravity/k)*fa-gravity*a/k;
      if(y<=.004)continue;
      const fade=Math.min(1,(1-a/s.life)*2.75,60*a,10*y);
      const light=s.energy*fade*(1-.42*a/s.life);
      heads.setXYZW(live,s.x+s.vx*fa,y,s.z+s.vz*fa,s.width);
      tails.setXYZW(live,s.x+s.vx*fb,s.y+(s.vy+gravity/k)*fb-gravity*b/k,s.z+s.vz*fb,light);
      live++;
    }
    geometry.instanceCount=live;
    heads.needsUpdate=tails.needsUpdate=true;
    lastTip.copy(tip);
    lastTime=t;
  }
  geometry.instanceCount=0;
  function dispose(){
    rig.removeFromParent();
    for(const mesh of [arc,flare,smoke,sparks,seam]){
      mesh.geometry.dispose();
      mesh.material.dispose();
    }
    glow.dispose();
  }
  return {update,dispose};
}
