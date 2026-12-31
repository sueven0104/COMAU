// Run in a prepared site directory. Everything uses the sealed demo or test workbooks.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {existsSync, readdirSync, readFileSync} from 'node:fs';
import {dirname, join, resolve} from 'node:path';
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
const cases = JSON.parse(execFileSync(join(root, 'quotes/.venv/bin/python'),
  ['-B', join(here, 'workbook_reference.py'), root], {encoding: 'utf8', maxBuffer: 8 * 1024 ** 2}));

prepareSQLite();
const py = await loadPyodide();
await py.loadPackage('sqlite3');
const engine = join(site, 'engine');
for (const file of readdirSync(engine, {recursive:true})) {
  if (!file.endsWith('.py') && file !== 'demo.db' && file !== 'spreadsheets.zip') continue;
  const path = '/engine/' + file;
  py.FS.mkdirTree(dirname(path));
  py.FS.writeFile(path, readFileSync(join(engine, file)));
}
py.FS.writeFile('/engine/workbook_checks.py', readFileSync(join(here, 'workbook_checks.py')));
const handle = py.runPython(`
import json, sys
sys.path[:0] = ['/engine', '/engine/spreadsheets.zip']
from app import masking
masking.set_enabled(False)
masking._new_coefficient = lambda: 0.86
from workbooks import handle, INPUT, OUTPUT
from workbook_checks import change_locked_column, check_clean, check_prices, edit, snapshot
handle
`);
const output = '/tmp/output.xlsx';
const input = '/tmp/upload.xlsx';
const action = (name, payload) => {
  if (py.FS.analyzePath(output).exists) py.FS.unlink(output);
  return JSON.parse(handle(name, JSON.stringify(payload)));
};
const batches = new Set();
let books = 0, modelCalls = 0;
for (const {label, data, payload, sample, calls, upload, exports} of cases) {
  const requests = [];
  globalThis.modelCall = (op, system, user) => {
    requests.push({op,system,user});
    return calls[requests.length - 1]?.text ?? '{}';
  };
  try {
    py.FS.writeFile(input, Buffer.from(data, 'base64'));
    const actual = action('upload',payload);
    const {batch_id, sample:actualSample, ...body} = actual;
    assert(batch_id && !batches.has(batch_id));
    batches.add(batch_id);
    assert.equal(actualSample, sample);
    if (body.form) {
      assert(body.form.revision);
      delete body.form.revision;
      if (sample.startsWith('forms-')) {
        assert.equal(body.form.live, payload.live);
        delete body.form.live;
      }
    }
    assert.deepStrictEqual(body, upload);
    for (const [name, expected] of Object.entries(exports)) {
      const refill = name === 'refill' || name === 'standalone';
      const params = {masked:payload.masked};
      if (name !== 'standalone') params.batch_id = batch_id;
      if (refill) params.filename = '设备表_核价草稿.xlsx';
      const {headers} = action(refill ? 'refill' : name,params);
      if (expected.edits) {
        py.globals.set('edits', JSON.stringify(expected));
        py.runPython('check_prices(OUTPUT.read_bytes(), **json.loads(edits))');
      } else {
        const properties = Object.fromEntries(Object.entries(headers)
          .filter(([key]) => key !== 'Access-Control-Expose-Headers')
          .map(([key, value]) => [key.toLowerCase(), value]));
        assert.deepStrictEqual(properties,expected.headers);
        const contents = py.runPython('json.dumps(snapshot(OUTPUT.read_bytes(), site=True), allow_nan=False)');
        assert.deepStrictEqual(JSON.parse(contents),expected.book);
      }
      if (refill) py.runPython('check_clean(OUTPUT.read_bytes())');
      if (expected.invalid) {
        py.runPython('draft = OUTPUT.read_bytes(); INPUT.write_bytes(edit(draft, invalid=True))');
        assert.throws(() => action('refill', {batch_id,filename:'设备表_核价草稿.xlsx'}),
          error => error.message.includes(expected.invalid));
        assert(!py.FS.analyzePath(output).exists);
        for (const [column, reason] of Object.entries(expected.locked)) {
          py.globals.set('column',column);
          py.runPython('INPUT.write_bytes(change_locked_column(draft, column))');
          for (const args of [{batch_id}, {}]) {
            assert.throws(() => action('refill', {...args,filename:'设备表_核价草稿.xlsx'}),
              error => error.message.includes(reason));
            assert(!py.FS.analyzePath(output).exists);
          }
        }
        py.runPython('INPUT.write_bytes(edit(draft))');
      }
      books++;
    }
    assert.deepStrictEqual(requests,calls.map(({op,system,user})=>({op,system,user})));
    modelCalls += requests.length;
    console.log('PASS',label,actual.count,'items',Object.keys(exports).join(', '));
  } catch (error) {
    console.error('FAIL',label);
    throw error;
  }
}
handle.destroy();
console.log('PASS',cases.length,'workbook comparisons,',books,'exports,',modelCalls,'model responses replayed');
