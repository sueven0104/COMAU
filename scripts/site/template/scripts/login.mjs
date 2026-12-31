import {build} from 'esbuild';
import {readFileSync} from 'node:fs';

const text = file => readFileSync(file, 'utf8');
const image = (file, mime) => 'data:image/' + mime + ';base64,' + readFileSync(file).toString('base64');

// Keep the Worker gate self-contained. Anonymous visitors need no public
// JavaScript, logo, texture, database or engine routes.
export async function login() {
  const {outputFiles} = await build({
    entryPoints:['login/scene.js'], bundle:true, format:'iife', target:'es2021',
    minify:true, legalComments:'inline', write:false, charset:'utf8'
  });
  const studio = '/*! ' + text('node_modules/three/LICENSE') + ' */\n' + outputFiles[0].text;
  const scripts = {
    'weld.min.js':studio, 'sculpture.js':text('login/sculpture.js'),
    'tunnel.js':text('login/tunnel.js'), 'login.js':text('login/login.js')
  };
  const html = text('worker/login.html')
    .replace('<link rel="stylesheet" href="/login-assets/login.css">', () => '<style>' + text('login/login.css') + '</style>')
    .replace(/<script src="\/login-assets\/([\w.-]+)"><\/script>/g, (_,file) =>
      '<script>' + scripts[file].replace(/<\/script/gi,'<\\/script') + '</script>')
    .replace(/\/login-assets\/((?:logo-mark|logo-word|favicon)\.png)/g, (_,file) => image('public/static/assets/' + file, 'png'))
    .replace('/login-assets/still.webp', () => image('login/still.webp', 'webp'));
  if (html.includes('/login-assets/') || !html.includes('<body data-login="password" data-mode="demo">') ||
      /data-demo-(?:pass|user)=/.test(html)) throw Error('Check login assets and Site-only sign-in mode');
  return html;
}
