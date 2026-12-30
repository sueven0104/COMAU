// Run node tests/parity.mjs in a Sites checkout with its Python engine prepared.
// COMAU_ROOT may point at another local COMAU checkout with quotes/.venv installed.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {existsSync, readFileSync, readdirSync} from 'node:fs';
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
const {snapshot, cases} = JSON.parse(execFileSync(join(root, 'quotes/.venv/bin/python'),
  ['-B', join(here, 'reference.py'), root], {encoding: 'utf8', maxBuffer: 4 * 1024 ** 2}));

// Run the browser engine in memory. Packages are local and model calls use recorded prompts.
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
py.FS.writeFile('/engine/parity_checks.py', readFileSync(join(here, 'parity_checks.py')));
const snapshotJSON = py.runPython(`
import json, sys
sys.path.insert(0, '/engine')
from bridge import ask
from app.routes import get_conn
from parity_checks import prepare
json.dumps(prepare(get_conn()))
`);
assert.deepStrictEqual(JSON.parse(snapshotJSON), snapshot);
console.log('PASS', snapshot.items.count, 'items and', snapshot.contacts.count, 'contacts');
const ask = py.globals.get('ask');

const scopes = new Map();
let count = 0;
for (const [index, {body, calls, result}] of cases.entries()) {
  const label = '#' + (index + 1) + ' ' + body.question;
  const requests = [], events = [];
  globalThis.modelCall = (op, system, user) => {
    requests.push({op, system, user});
    return calls[requests.length - 1]?.text ?? '{}';
  };
  globalThis.progress = (type, data) => events.push([type, JSON.parse(data)]);
  if (body.raw_id) {
    assert(scopes.has(body.raw_id), label);
    body.raw_id = scopes.get(body.raw_id);
  }
  try {
    const actual = JSON.parse(ask(JSON.stringify(body)));
    assert.deepStrictEqual(requests, calls.map(({op, system, user}) => ({op, system, user})));
    count += calls.length;
    // Each runtime returns its own scope token. Follow it through both raw pages.
    if (result.selection?.raw_id) {
      const token = actual.selection?.raw_id;
      assert.equal(typeof token, 'string');
      assert(token.length > 0 && ![...scopes.values()].includes(token));
      scopes.set(result.selection.raw_id, token);
      result.selection.raw_id = token;
    }
    assert.deepStrictEqual(actual, result);
    const [meta, ...deltas] = events;
    assert.equal(meta?.[0], 'meta');
    const {answer, ...summary} = result;
    const {kind, matched_count, masked} = summary;
    assert.deepStrictEqual(meta[1], kind ? {kind, matched_count, masked} : summary);
    assert(deltas.every(([type]) => type === 'delta'));
    assert.equal(deltas.map(([, data]) => data.text).join(''), kind ? '' : answer);
    console.log('PASS', label, actual.matched_count, actual.selection?.route || actual.kind || 'clarify');
  } catch (error) {
    console.error('FAIL', label);
    throw error;
  }
}
ask.destroy();
console.log('PASS', cases.length, 'local / Sites comparisons,', count, 'model requests replayed');
