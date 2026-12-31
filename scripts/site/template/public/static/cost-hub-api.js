// Full estimates and parsed lists can exceed a browser's localStorage quota.
// Read only the index for the plans table, keeping snapshots on this device.
function planStore(bundle, mode, operation) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('quoteintel.site.cost.' + bundle, 1);
    const fail = () => reject(Error('请检查此浏览器的站点存储权限和可用空间。'));
    request.onerror = fail;
    request.onupgradeneeded = () => {
      request.result.createObjectStore('summaries', {keyPath: 'id'});
      request.result.createObjectStore('snapshots', {keyPath: 'summary.id'});
    };
    request.onsuccess = () => {
      const db = request.result;
      try {
        const tx = db.transaction(['summaries', 'snapshots'], mode);
        tx.onabort = fail;
        const result = operation(tx.objectStore('summaries'), tx.objectStore('snapshots'));
        tx.oncomplete = () => resolve(result?.result);
      } catch {
        fail();
      } finally {
        db.close();
      }
    };
  });
}

async function plans(parts, {method, bundle, masked, body, workbook}) {
  if (masked) {
    if (!parts.length && method !== 'POST') return [];
    throw Error('展示脱敏期间暂停使用方案库。');
  }
  const read = fn => planStore(bundle, 'readonly', fn);
  const write = fn => planStore(bundle, 'readwrite', fn);
  if (!parts.length) {
    if (method === 'POST') {
      const plan = await workbook('cost', {operation: 'save', body});
      await write((summaries, snapshots) => {
        summaries.add({...plan.summary, savedAt: Date.now()});
        snapshots.add(plan);
      });
      return plan.summary;
    }
    const all = await read(summaries => summaries.getAll());
    return all.sort((a, b) => b.savedAt - a.savedAt);
  }
  const load = async id => {
    const plan = await read((_, snapshots) => snapshots.get(id));
    if (!plan) throw Error('未找到该报价测算方案');
    return plan;
  };
  const [id, action, baselineId] = parts;
  const current = await load(id);
  if (method === 'DELETE') {
    await write((summaries, snapshots) => {
      summaries.delete(id);
      snapshots.delete(id);
    });
    return {ok: true};
  }
  if (!action) return current;
  if (action === 'compare' && baselineId) {
    const baseline = await load(baselineId);
    return workbook('cost', {operation: 'compare', body: {baseline, current}});
  }
  throw Error('不支持的方案操作');
}

export async function costApi(context) {
  const {route, params, body, workbook, current} = context;
  const [operation, ...parts] = route.slice('/api/cost/'.length).split('/').map(decodeURIComponent);
  if (operation === 'plans') return Response.json(await plans(parts, context));
  const rates = Object.fromEntries(params);
  if (operation === 'parse-list') {
    const file = body.get('file');
    if (!file) throw Error('请选择已核价的客户清单或草稿。');
    return Response.json(await workbook('cost', {operation, rates}, file));
  }
  if (operation === 'from-batch') {
    const id = current(parts[0]).batch_id;
    const data = await workbook('cost', {operation, batch_id: id, rates});
    current(id);
    return Response.json(data);
  }
  const data = await workbook('cost', {operation, body});
  if (operation === 'export-v13') return new Response(data.bytes, {headers: data.headers});
  return Response.json(data);
}
