import * as T from 'three';
import {group,disc,batch} from './robot.js';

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
  sun(0x7354ff,4.75,-5,1,-3);
  sun(0x92dfff,4.65,2.5,4,-3.25);
  sun(0x818dff,.63,3,.6,2.3);
}
// The login page supplies the blueprint and dial. Only the turntable and its
// contact shadows belong to the 3D pass, including when the page is light.
function platform(scene){
  const matte=new T.MeshStandardMaterial({color:0x333271,roughness:.35,metalness:.48});
  const chrome=new T.MeshStandardMaterial({color:0xaba2ff,roughness:.21,metalness:.72});
  const stage=group(scene,0,-.043,0);
  stage.scale.set(.843,1,.843);
  const light=c=>new T.MeshBasicMaterial({color:c,toneMapped:false});
  const cyan=light(0x62c9ff),edge=light(0xc2cbff),strip=light(0x7773dc),white=light(0xbbf6ff);
  disc(stage,matte,0,-.078,0,3.125,.16,'y',3.08,144);
  disc(stage,chrome,0,.003,0,3.04,.024,'y',3.025,144);
  disc(stage,matte,0,.021,0,2.989,.032,'y',2.968,144);
  function hoop(r,width,m,angle=0,len=tau,h=.041){
    const a=new T.Mesh(new T.RingGeometry(r-width,r,200,1,angle,len),m);a.rotation.x=-Math.PI/2;a.position.y=h;stage.add(a);
  }
  hoop(3.107,.011,cyan,0,tau,-.003);hoop(2.987,.006,edge);
  hoop(2.861,.004,strip);hoop(2.795,.008,cyan);hoop(2.648,.003,strip);hoop(2.39,.003,strip);
  for(let i=0;i<16;i++)hoop(2.92,.021,i%4===2?white:strip,i*tau/16+.03,i%4===2?.23:.083);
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
    const shadow=new T.Mesh(new T.PlaneGeometry(2.68,2.68),new T.MeshBasicMaterial({map:soft,transparent:true,depthWrite:false}));
    shadow.position.set(x,.001,0);shadow.rotation.x=-Math.PI/2;scene.add(shadow);
  }
}
export function stage(scene,renderer){
  lighting(scene,renderer);
  platform(scene);
}
