import {build} from 'esbuild';
import {readFileSync,existsSync} from 'node:fs';
const inline=(file,mime)=>'data:image/'+mime+';base64,'+readFileSync(file).toString('base64');
export async function login(){
 const {outputFiles}=await build({entryPoints:['login/scene.js'],bundle:true,format:'iife',target:'es2021',minify:true,legalComments:'inline',write:false,charset:'utf8'});
 const files={STYLE:readFileSync('login/login.css','utf8'),SCENE:'/*! '+readFileSync('node_modules/three/LICENSE','utf8')+' */\n'+outputFiles[0].text.replace(/<\/script/gi,'<\\/script'),
   MARK:inline('public/static/assets/logo-mark.png','png'),WORD:inline('public/static/assets/logo-word.png','png'),
   FAVICON:inline('public/static/assets/favicon.png','png'),
   STILL:existsSync('login/still.webp')?inline('login/still.webp','webp'):inline('public/static/assets/arm.svg','svg+xml')};
 return readFileSync('worker/login.html','utf8').replace(/@@([A-Z]+)@@/g,(_,id)=>files[id]);
}
