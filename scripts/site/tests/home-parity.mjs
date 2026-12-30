// Run node tests/home-parity.mjs with the local COMAU checkout and a prepared Sites engine.
// Compare every homepage question and all pages. No model or remote service is required.
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {existsSync, readFileSync, readdirSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {loadPyodide} from 'pyodide';
import {prepareSQLite} from '../scripts/python.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const site = dirname(here);
let root = resolve(process.env.COMAU_ROOT || site);
while (!existsSync(join(root, 'quotes/app/web/server.py'))) {
  if (dirname(root) === root) throw Error('Set COMAU_ROOT to a COMAU checkout.');
  root = dirname(root);
}
prepareSQLite();
const py = await loadPyodide();
await py.loadPackage('sqlite3');
const engine = join(site, 'engine');
for (const file of readdirSync(engine, {recursive: true})) {
  if (!file.endsWith('.py') && file !== 'demo.db') continue;
  const path = '/engine/' + file;
  py.FS.mkdirTree(dirname(path));
  py.FS.writeFile(path, readFileSync(join(engine, file)));
}
const ask = py.runPython(`
import sys
sys.path.insert(0, '/engine')
from bridge import ask
ask
`);
globalThis.modelCall = () => { throw Error('Unexpected model call'); };
const meta = JSON.parse(readFileSync(join(site, 'public/data/index.json'), 'utf8')).meta;
const categories = meta.category_stats.length;
const projects = meta.projects.length;
const pairs = Object.values(meta.project_categories).flat().length;
const expected = 3 * (projects + categories + pairs);
console.log({projects, categories, pairs, expected});

// Stream responses so even a larger demo only needs one batch of rows in memory.
const child = spawn(join(root, 'quotes/.venv/bin/python'),
  ['-B', join(here, 'home_reference.py'), root], {stdio: ['ignore', 'pipe', 'inherit']});
const exit = once(child, 'close');
const lines = createInterface({input: child.stdout, crlfDelay: Infinity});
const unique = new Set();
let pages = 0, citations = 0, expectedPages = 0, firstPageRows = 0;
try {
  for await (const line of lines) {
    const row = JSON.parse(line);
    if (row.meta) {
      assert.deepStrictEqual(row.meta, meta);
      assert.deepStrictEqual(row.actions, ['各家报价对比？', '最低成交价是多少？', '价格区间是多少？']);
      continue;
    }
    const {body, result} = row;
    const events = [];
    globalThis.progress = (type, data) => events.push([type, JSON.parse(data)]);
    try {
      const actual = JSON.parse(ask(JSON.stringify({...body, masked: false})));
      assert.deepStrictEqual(actual, result);
      const {answer, ...summary} = result;
      assert.deepStrictEqual(events, [['meta', summary], ['delta', {text: answer}]]);
      assert.equal(actual.overview.page, body.page || 0);
      if (!body.page) {
        unique.add(JSON.stringify(body));
        expectedPages += actual.overview.pages;
        firstPageRows += actual.citations.length;
      }
      citations += actual.citations.length;
      if (++pages % 250 === 0) console.log('PASS', unique.size, 'questions,', pages, 'pages');
    } catch (error) {
      console.error('FAIL', body);
      throw error;
    }
  }
  assert.equal((await exit)[0], 0);
  assert.equal(unique.size, expected);
  assert.equal(pages, expectedPages);
  console.log('PASS', {questions: unique.size, firstPageRows, pages, citations});
} finally {
  ask.destroy();
  if (child.exitCode === null) child.kill();
}
