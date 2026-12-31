// Refresh the local, offline login bundle using the same pinned tools as the Site.
import {createRequire} from 'node:module';
import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

const root=fileURLToPath(new URL('../../',import.meta.url));
const source=join(root,'scripts/site/template');
const dependencies=join(root,'sites/quoteintel-roadshow/node_modules');
const manifest=JSON.parse(readFileSync(join(source,'package.json'),'utf8'));
for(const name of ['three','esbuild']){
  const {version}=JSON.parse(readFileSync(join(dependencies,name,'package.json'),'utf8'));
  if(version!==manifest.devDependencies[name])throw Error('Use the Site version of '+name);
}
const {build}=createRequire(import.meta.url)(join(dependencies,'esbuild'));
const {outputFiles}=await build({
  absWorkingDir:source,entryPoints:['login/scene.js'],nodePaths:[dependencies],
  bundle:true,format:'iife',target:'es2021',minify:true,legalComments:'inline',write:false,charset:'utf8'
});
const license=readFileSync(join(dependencies,'three/LICENSE'),'utf8');
const js=outputFiles[0].text.replace(/<\/script/gi,'<\\/script');
const file=join(root,'quotes/app/web/login/weld.min.js');
mkdirSync(dirname(file),{recursive:true});
writeFileSync(file,'/*! '+license+' */\n'+js);
