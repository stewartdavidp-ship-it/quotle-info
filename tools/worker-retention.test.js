'use strict';
// The nightly scheduled() in the quotle-community Worker must keep the promise /privacy/ makes:
// an optional email is erased once its report is closed, or after 90 days if it is still open.
// Runs the Worker's real SQL against an in-memory SQLite built from worker/schema.sql.
// Run: node --test tools/worker-retention.test.js   (needs node:sqlite — Node 22.13+)
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { pathToFileURL } = require('url');
const { DatabaseSync } = require('node:sqlite');

// Same reason as worker-health.test.js: load the Worker as a .mjs so an ancestor package.json
// saying "type": "commonjs" cannot make Node misread it.
const workerUrl = (() => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'quotle-worker-'));
  const file = path.join(dir, 'index.mjs');
  fs.copyFileSync(path.resolve(__dirname, '../worker/src/index.js'), file);
  return pathToFileURL(file).href;
})();

// The slice of D1 that forgetEmails() uses, over node:sqlite. batch() runs in one transaction.
function d1(db) {
  const stmt = (sql, args = []) => ({
    bind: (...a) => stmt(sql, a),
    run: () => ({ meta: { changes: Number(db.prepare(sql).run(...args).changes) } }),
  });
  return {
    prepare: (sql) => stmt(sql),
    batch: async (stmts) => {
      db.exec('BEGIN');
      try { const out = stmts.map((s) => s.run()); db.exec('COMMIT'); return out; }
      catch (e) { db.exec('ROLLBACK'); throw e; }
    },
  };
}

const NOW = Date.parse('2026-12-09T08:17:00Z');
const daysAgo = (n) => new Date(NOW - n * 86400000).toISOString();

function seed() {
  const db = new DatabaseSync(':memory:');
  db.exec(fs.readFileSync(path.resolve(__dirname, '../worker/schema.sql'), 'utf8'));
  const nom = db.prepare('INSERT INTO nominations (id,quote,author,email,status,created) VALUES (?,?,?,?,?,?)');
  nom.run(1, 'q', 'a', 'open-new@example.com', 'pending', daysAgo(10));   // keep: open, young
  nom.run(2, 'q', 'a', 'open-old@example.com', 'pending', daysAgo(91));   // erase: open past 90 days
  nom.run(3, 'q', 'a', 'approved@example.com', 'approved', daysAgo(1));   // erase: closed
  nom.run(4, 'q', 'a', 'rejected@example.com', 'rejected', daysAgo(1));   // erase: closed
  nom.run(5, 'q', 'a', null, 'approved', daysAgo(1));                     // nothing to erase
  const src = db.prepare('INSERT INTO source_submissions (id,slug,url,email,status,created) VALUES (?,?,?,?,?,?)');
  src.run(1, 's', '', 'r-open@example.com', 'pending', daysAgo(89));      // keep
  src.run(2, 's', '', 'r-accepted@example.com', 'accepted', daysAgo(2)); // erase
  src.run(3, 's', '', 'r-undated@example.com', 'pending', null);          // erase: age unknown
  db.prepare('INSERT INTO email_sends (idempotency_key,kind,ref_id,to_email,subject,body,mode,status,created) VALUES (?,?,?,?,?,?,?,?,?)')
    .run('source:2', 'source', 2, 'r-accepted@example.com', 'subj', 'body', 'send', 'sent', daysAgo(2));
  return db;
}

async function runNightly(db) {
  const worker = (await import(workerUrl)).default;
  const pending = [];
  await worker.scheduled({ scheduledTime: NOW, cron: '17 8 * * *' }, { DB: d1(db) }, { waitUntil: (p) => pending.push(p) });
  assert.equal(pending.length, 1, 'scheduled() must hand its work to waitUntil');
  return pending[0];
}

test('closed reports and reports open past 90 days lose their email; young open ones keep it', async () => {
  const db = seed();
  const out = await runNightly(db);
  const emails = (table) => Object.fromEntries(db.prepare(`SELECT id, email FROM ${table} ORDER BY id`).all().map((r) => [r.id, r.email]));
  assert.deepEqual(emails('nominations'), { 1: 'open-new@example.com', 2: null, 3: null, 4: null, 5: null });
  assert.deepEqual(emails('source_submissions'), { 1: 'r-open@example.com', 2: null, 3: null });
  assert.deepEqual({ nominations: out.nominations, reports: out.reports, mail: out.mail }, { nominations: 3, reports: 2, mail: 1 });
});

test('the reply log loses the address but keeps the row, so a report can never be emailed twice', async () => {
  const db = seed();
  await runNightly(db);
  const rows = db.prepare('SELECT idempotency_key, to_email, status FROM email_sends').all();
  assert.deepEqual(rows.map((r) => ({ ...r })), [{ idempotency_key: 'source:2', to_email: '', status: 'sent' }]);
});

test('reports themselves are never deleted, and a second night changes nothing', async () => {
  const db = seed();
  await runNightly(db);
  const again = await runNightly(db);
  assert.deepEqual({ nominations: again.nominations, reports: again.reports, mail: again.mail }, { nominations: 0, reports: 0, mail: 0 });
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM nominations').get().n, 5);
  assert.equal(db.prepare('SELECT COUNT(*) AS n FROM source_submissions').get().n, 3);
});

test('a D1 failure rejects, so a broken night shows as an error rather than a clean run', async () => {
  const worker = (await import(workerUrl)).default;
  const pending = [];
  const env = { DB: { prepare: () => ({ bind() { return this; } }), batch: async () => { throw new Error('D1_ERROR'); } } };
  await worker.scheduled({ scheduledTime: NOW }, env, { waitUntil: (p) => pending.push(p) });
  await assert.rejects(pending[0], /D1_ERROR/);
});
