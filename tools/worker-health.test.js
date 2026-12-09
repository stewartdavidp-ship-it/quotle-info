'use strict';
// GET /healthz on the quotle-community Worker must be able to FAIL. Run: node --test tools/worker-health.test.js
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { pathToFileURL } = require('url');

// The Worker is an ES module in a .js file, and this repo has no package.json. Node decides how to
// read a .js file from the NEAREST package.json, so on a machine with one above the checkout that
// says "type": "commonjs" (David's laptop has ~/package.json) every test died on `export default`
// without ever reaching /healthz. Loading a .mjs copy makes the module type explicit everywhere.
const workerUrl = (() => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'quotle-worker-'));
  const file = path.join(dir, 'index.mjs');
  fs.copyFileSync(path.resolve(__dirname, '../worker/src/index.js'), file);
  return pathToFileURL(file).href;
})();
const get = async (env) => {
  const worker = (await import(workerUrl)).default;
  const res = await worker.fetch(new Request('https://quotle-community.example/healthz'), env);
  return { status: res.status, body: await res.json() };
};
// A D1 stand-in: prepare(sql).all() resolves, rejects, or never settles.
const db = (all) => ({ DB: { prepare: (sql) => ({ all: () => all(sql) }) } });

test('a working D1 read is 200 ok:true, and it really reads a table', async () => {
  let asked = '';
  const r = await get(db(async (sql) => { asked = sql; return { results: [] }; }));
  assert.equal(r.status, 200);
  assert.deepEqual(r.body, { ok: true, database: true });
  assert.match(asked, /FROM votes/);
});

test('a D1 read that throws is 503 ok:false database:false', async () => {
  const r = await get(db(async () => { throw new Error('D1_ERROR: no such table: votes'); }));
  assert.equal(r.status, 503);
  assert.deepEqual(r.body, { ok: false, database: false });
});

test('a missing DB binding is 503, not a crash', async () => {
  const r = await get({});
  assert.equal(r.status, 503);
  assert.equal(r.body.ok, false);
});

test('a D1 read that hangs times out to 503 well inside the watcher’s 15 s', async () => {
  const realSetTimeout = global.setTimeout;
  global.setTimeout = (fn) => realSetTimeout(fn, 0); // fast-forward the 5 s timeout
  try {
    const r = await get(db(() => new Promise(() => {})));
    assert.equal(r.status, 503);
    assert.equal(r.body.database, false);
  } finally {
    global.setTimeout = realSetTimeout;
  }
});
