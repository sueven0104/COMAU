// 登录成功后，镜头从模型中心穿过刻度环。临时画布不读取或复制表单。
(() => {
  'use strict';
  const turn = 2 * Math.PI;
  const dimensions = ['Ø 80 H7', 'R 24', 'M12 × 1.75', '45°', 'Ø 32 h6', '± 0.05', 'R 16', '120°'];
  const smooth = (from, to, t) => {
    const x = Math.max(0, Math.min(1, (t - from) / (to - from)));
    return x * x * x * (10 - 15 * x + 6 * x * x);
  };

  // Stable particle identities across the whole shot, including the page change.
  function randomStream(seed) {
    return () => {
      seed=(Math.imul(1664525,seed)+1013904223)>>>0;
      return seed / 4294967296;
    };
  }
  // Soft optical bloom around a thin, tapered white-hot core. Only the
  // length changes at speed, so even a near ray has no rectangular end.
  function beam(tint) {
    const image=document.createElement('canvas');
    image.width=384;image.height=48;
    const pen=image.getContext('2d');
    const texture=pen.createImageData(image.width,image.height);
    const rgb=tint.match(/../g).map(v=>parseInt(v,16));
    for(let x=0;x<image.width;x++){
      const t=x/(image.width-1);
      const fade=smooth(0,.15,t)*(1-smooth(.81,1,t));
      for(let y=0;y<image.height;y++){
        const d=(y-23.5)/(9.5+14*t);
        const core=Math.exp(-200*d*d), bloom=.57*Math.exp(-30*d*d)+.15*Math.exp(-4.5*d*d);
        const index=4*(y*image.width+x);
        for(let k=0;k<3;k++)texture.data[index+k]=rgb[k]+(255-rgb[k])*core*.94;
        texture.data[index+3]=255*fade*Math.min(1,bloom+.85*core)*(.55+.45*t);
      }
    }
    pen.putImageData(texture,0,0);
    return image;
  }
  function stars(unit) {
    const random=randomStream(3762);
    const colors=['548aff','87d7ff','7e77fa','a5e7ff'];
    const strips=colors.map(beam);
    const count=Math.round(Math.max(720,Math.min(1280,unit*2.6)));
    return Array.from({length:count},(_,i)=>({
      a:random()*turn,
      r:.014+2.5*random()**.86,
      power:random()**2.45,
      drift:.83+.33*random(),
      strip:strips[i%4],
    }));
  }

  // The diffuse helices behind the engraved rings are baked once. The
  // foreground filaments unwind into straight lines as the camera levels.
  function vortex() {
    const image=document.createElement('canvas');
    image.width=image.height=944;
    const pen=image.getContext('2d');
    pen.translate(472,472);
    pen.globalCompositeOperation='lighter';
    pen.lineCap='round';
    const random=randomStream(619);
    const colors=['#517aff','#9551f7','#5e63e8','#29abff','#818cff'];
    for(let i=0;i<1060;i++){
      const k=i%5, depth=random()*3.45, r=462*Math.exp(-depth);
      const scatter=random()+random()+random()-1.5;
      const a=k*turn/5-depth*.82+scatter*.63;
      const span=.06+random()*.96;
      pen.lineWidth=Math.max(.6,r*(i<230?.08+.29*random():.001+.021*random()**5));
      pen.strokeStyle=colors[k];
      pen.globalAlpha=(i<230?.048:.034+random()*.21)*smooth(0,.4,depth);
      pen.beginPath();
      for(let j=0;j<=16;j++){
        const d=(j/16-.5)*span, theta=a+d*(.82+.15*scatter), size=r*Math.exp(d);
        pen.lineTo(size*Math.cos(theta),size*Math.sin(theta));
      }
      pen.stroke();
    }
    return image;
  }

  function flight(canvas, origin) {
    const w=innerWidth, h=innerHeight;
    const unit=Math.min(w,h)/2, edge=Math.hypot(w,h)/2;
    const scale=Math.min(devicePixelRatio,1.75,Math.sqrt(2e6/(w*h)));
    canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);
    const ctx=canvas.getContext('2d');
    if(!ctx || !unit)return;
    ctx.scale(scale,scale);
    ctx.textAlign='center';
    ctx.textBaseline='middle';
    const ink='#d9e6ff', colors=['#86c7ff','#b6a4ff','#8ae8ff'];
    const rays=stars(unit);
    // A translucent center leaves depth and negative space between the rays.
    const sky=ctx.createRadialGradient(0,0,0,0,0,edge);
    sky.addColorStop(0,'#060920');
    sky.addColorStop(.32,'#0e1334');
    sky.addColorStop(.76,'#0c102a');
    sky.addColorStop(1,'#05091d');
    let nebula;
    function starField(t,roll,align) {
      const advance=smooth(.01,.71,t), thrust=smooth(.526,.718,t);
      const coast=smooth(.586,1.03,t), heat=smooth(.56,.79,t);
      const exit=smooth(.83,1,t);
      const offset=.46+.47*advance-.32*thrust+.17*coast+.34*exit;
      const stretch=.028*align+.88*thrust+.245*coast;
      ctx.save();
      ctx.globalCompositeOperation='lighter';
      ctx.rotate(roll);
      ctx.fillStyle='#dcf5ff';
      for(const {a,r,power,drift,strip} of rays) {
        const start=unit*r*(offset+.06*(drift-1)*advance);
        if(start>edge+32)continue;
        const theta=a+(1-align)*.28*Math.log(r);
        const length=unit*r*stretch*(1.55+2.85*power)*drift;
        const size=(.68+2.42*power)*Math.min(1,.46+r);
        const alpha=(.36+.64*align)*Math.min(1,.23+.84*power+.21*heat);
        const line=smooth(0,4*size,length);
        if(line<1){
          ctx.globalAlpha=alpha*(1-line);
          ctx.beginPath();
          ctx.arc(start*Math.cos(theta),start*Math.sin(theta),.59*size,0,turn);
          ctx.fill();
        }
        if(line>0){
          const width=Math.min(length,size*(5.5+5.4*heat));
          // Clip the offscreen texture, not the light trail itself.
          const sampled=Math.min(length,edge+24-start);
          ctx.save();
          ctx.rotate(theta);
          ctx.globalAlpha=alpha*line;
          ctx.drawImage(strip,0,0,strip.width*sampled/length,strip.height,start,-width/2,sampled,width);
          ctx.restore();
        }
      }
      ctx.restore();
    }

    function dial(index, radius, angle, opacity) {
      const color = colors[index % 3];
      ctx.save();
      ctx.rotate(angle);
      ctx.globalAlpha = opacity * .52;
      ctx.beginPath();
      ctx.arc(0, 0, radius, 0, turn);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.stroke();
      if (index % 2) {
        ctx.globalAlpha = opacity * .85;
        ctx.strokeStyle = ink;
        ctx.beginPath();
        for (let i = 0; i < 120; i++) {
          const a = i * turn / 120, x = radius * Math.cos(a), y = radius * Math.sin(a);
          const length = i % 5 ? .984 : .95;
          ctx.moveTo(x, y);
          ctx.lineTo(x * length, y * length);
        }
        ctx.stroke();
        for (let i = 0; i < 6; i++) {
          const a = i * turn / 6;
          ctx.beginPath();
          ctx.lineWidth = Math.min(5, radius / 78);
          ctx.strokeStyle = colors[i % 3];
          ctx.arc(0, 0, radius * 1.018, a, a + .32);
          ctx.stroke();
        }
        // 工程标注随轴向距离放大，飞出画面时保持正向。
        if (radius > 120) {
          ctx.globalAlpha = opacity * smooth(120, 200, radius);
          ctx.font = '500 ' + Math.min(24, radius * .064) + 'px monospace';
          ctx.fillStyle = ink;
          for (let i = 0; i < 3; i++) {
            ctx.save();
            ctx.rotate(i * turn / 3 + .16);
            ctx.translate(radius * .82, 0);
            ctx.rotate(-angle - i * turn / 3 - .16);
            ctx.fillText(dimensions[(index + 3 * i) % dimensions.length], 0, 0);
            ctx.restore();
          }
        }
      }
      ctx.restore();
    }

    return t => {
      const settle=1-smooth(0,.32,t);
      const surge=smooth(.075,.885,t),align=smooth(.30,.70,t);
      const spin=.3+1.48*t+1.08*surge;
      const roll=-1.5*(1-smooth(0,.72,t));
      const travel=1.8*t+11*surge;
      const sway=unit*(1-settle)*(1-align);
      const x=w/2+((origin?.x??w/2)-w/2)*settle+sway*.14*Math.sin(turn*t-.8);
      const y=h/2+((origin?.y??h/2)-h/2)*settle+sway*.095*Math.cos(turn*t+.5);
      ctx.save();
      ctx.translate(x,y);
      ctx.fillStyle=sky;
      ctx.fillRect(-x,-y,w,h);
      if(t<.77){
        const unwind=1-smooth(.35,.77,t);
        const reach=edge+unit*(.8+.58*surge);
        ctx.globalCompositeOperation='lighter';
        nebula??=vortex();
        ctx.save();
        ctx.rotate(.71*spin);
        ctx.globalAlpha=.79*unwind;
        ctx.drawImage(nebula,-reach,-reach,2*reach,2*reach);
        ctx.restore();
        for(let i=0;i<68;i++){
          ctx.beginPath();
          const twist=(.58+.32*Math.sin(i*7))*(1-align);
          for(let j=0;j<=56;j++){
            const depth=3.62*j/56-2.26;
            const r=unit*Math.exp(depth),a=spin+i*2.39996+twist*depth;
            ctx.lineTo(r*Math.cos(a),r*Math.sin(a));
          }
          ctx.globalAlpha=unwind*(i%4?.135:.33);
          ctx.strokeStyle=colors[i%3];ctx.lineWidth=i%13?.72:1.25;
          ctx.stroke();
        }
        const rings=1-smooth(.38,.66,t);
        for(let i=Math.ceil(travel/.68);i*.68<travel+9;i++){
          const z=i*.68-travel;
          if(z<.18)continue;
          const r=unit/z;
          const alpha=rings*smooth(.11,.34,1/z)*(1-smooth(edge,edge*1.36,r));
          if(alpha>.005)dial(i,r,spin+i*.35,alpha);
        }
        // A narrow luminous throat contracts before the star field accelerates.
        const hole=unit*(.087-.056*align);
        const rim=ctx.createRadialGradient(0,0,0,0,0,hole*3.25);
        for(const [at,color] of [[0,'#03061b'],[.271,'#060a24'],[.30,'#aed8ff'],[.31,'#effcff'],[.358,'#4b9ef4cc'],[.52,'#7655de52'],[1,'#6654eb00']])rim.addColorStop(at,color);
        ctx.globalCompositeOperation='source-over';
        ctx.globalAlpha=1-smooth(.44,.70,t);
        ctx.fillStyle=rim;
        ctx.fillRect(-4*hole,-4*hole,8*hole,8*hole);
        ctx.globalAlpha=1;
      }
      starField(t,roll,align);
      if(t<.22){
        const open=smooth(0,.22,t)*edge*1.52;
        const mask=ctx.createRadialGradient(0,0,open,0,0,open+unit*.47);
        mask.addColorStop(0,'#fff');mask.addColorStop(1,'#ffffff00');
        ctx.globalCompositeOperation='destination-in';
        ctx.fillStyle=mask;
        ctx.fillRect(-x,-y,w,h);
      }
      if(t>.84){
        const reveal=smooth(.84,1,t),radius=edge*reveal, feather=unit*(.28+.6*reveal);
        const mask=ctx.createRadialGradient(0,0,Math.max(0,radius-feather),0,0,radius+feather);
        mask.addColorStop(0,'#fff');mask.addColorStop(1,'#ffffff00');
        ctx.globalCompositeOperation='destination-out';
        ctx.globalAlpha=smooth(.84,.965,t);
        ctx.fillStyle=mask;
        ctx.fillRect(-x,-y,w,h);
        canvas.style.opacity=String(1-reveal);
      }
      ctx.restore();
    };
  }

  // The login and the authenticated page are different documents. Resume the
  // same seeded light field after navigation using just a short-lived timestamp.
  const handoff = 'qi-flight-start';
  const duration = 2850, cut = .80;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const forced = matchMedia('(forced-colors: active)');
  function play(origin, onDone, arriving) {
    if (document.hidden || reduced.matches || forced.matches) return onDone();
    const canvas = document.createElement('canvas');
    canvas.setAttribute('aria-hidden','true');
    canvas.className = 'quote-entry';
    canvas.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:9999';
    const controller = new AbortController();
    const options = {capture:true,passive:true,signal:controller.signal};
    let frame, start;
    function finish() {
      if(controller.signal.aborted)return;
      controller.abort();
      cancelAnimationFrame(frame);
      canvas.remove();
      onDone();
    }
    for(const event of ['pointerdown','click','keydown','wheel','scroll','pagehide','resize','blur'])
      window.addEventListener(event,finish,options);
    document.addEventListener('visibilitychange',finish,options);
    canvas.addEventListener('contextlost',finish,options);
    reduced.addEventListener('change',finish,options);
    forced.addEventListener('change',finish,options);
    let draw;
    try { draw=flight(canvas,origin); } catch { return finish(); }
    if(!draw)return finish();
    (document.body || document.documentElement).appendChild(canvas);
    const from=arriving?cut:0;
    const until=arriving?1:cut;
    function animate(now) {
      start??=now;
      const t=from+(now-start)/duration;
      try { draw(Math.min(until,t)); } catch { return finish(); }
      if(t<until){
        frame=requestAnimationFrame(animate);
      } else if(arriving){
        finish();
      } else {
        try { sessionStorage.setItem(handoff,String(Date.now())); } catch { /* No storage: navigate normally. */ }
        controller.abort();
        // Hold the frame while the browser fetches the workbench.
        onDone();
      }
    }
    if(arriving){
      try { draw(cut); } catch { return finish(); }
    }
    frame=requestAnimationFrame(animate);
    return finish;
  }

  if(document.currentScript?.hasAttribute('data-arrival')){
    let when;
    try {
      when=Number(sessionStorage.getItem(handoff));
      sessionStorage.removeItem(handoff);
    } catch { return; }
    if(when && Date.now()-when<5000)play(null,()=>{},true);
  } else {
    window.quoteEntry=({origin,onDone})=>play(origin,onDone,false);
  }
})();
