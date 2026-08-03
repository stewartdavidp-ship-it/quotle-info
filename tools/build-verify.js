#!/usr/bin/env node
'use strict';
/*
 * build-verify.js — emit /verify-index.json, the machine verdict index behind the public
 * /verify API (the Cloudflare Worker fetches this file, so the API auto-tracks the live corpus
 * without a Worker redeploy per wave).
 *
 * One entry per verified quote: normalized text (for lookup) + the verdict fields an agent needs
 * — who really said it, who it's misattributed to, confidence, rights, and the canonical URL.
 */
const fs = require('fs');
const path = require('path');
// Reuse template.js's plain() — it decodes accented named entities (æ, è, é…) instead of dropping
// them to a space, so citations/credits like "De Hæresibus" or "Barère" come out right.
const { creditLine, buildImagePrompts, plain, realAuthorName } = require('./template');
const { falseCredits } = require('./credits'); // creditedTo: string OR array, minus any credit that IS the real author
const ROOT = path.resolve(__dirname, '..');
const QUOTES_DIR = path.join(ROOT, 'data', 'quotes');
const SONGS_DIR = path.join(ROOT, 'data', 'songs');
const ORIGIN = 'https://quotle.info';
// norm lives in tools/norm.js — see that file for why quote ENTITIES are deleted rather than
// spaced, and why the three former hand-synced copies are now one. It matters most HERE: `n` is
// the lookup key the /verify Worker matches queries against, and the Worker's own normQ has no
// entity rule, so an entity-bearing quote indexed as "i ve had" could never be found by a query
// typed as "I've had".
const { norm } = require('./norm');
const axesOf = (s) => (Array.isArray(s.axes) && s.axes.length ? s.axes : ['recording']);

const entries = [];
for (const f of fs.readdirSync(QUOTES_DIR)) {
  if (!f.endsWith('.json')) continue;
  let r; try { r = JSON.parse(fs.readFileSync(path.join(QUOTES_DIR, f), 'utf8')); } catch (_) { continue; }
  const q = r.displayQuote || '';
  const fc = falseCredits(r);
  // The legacy fallback (misattribution.items[0].who) has to clear the SAME bar. Once falseCredits
  // correctly returns nothing for a right-person-wrong-words record, an unfiltered fallback simply
  // re-imports the false claim from the fact-check row — which on those records is about the wording
  // and names the true author. 14 records took that path the first time this was measured.
  const fallbackWho = (r.confidence === 'disputed' && r.misattribution && r.misattribution.items
    && r.misattribution.items[0] && r.misattribution.items[0].who) || '';
  const credited = fc[0] || (falseCredits({ ...r, creditedTo: fallbackWho })[0] || '');
  entries.push({
    slug: r.quoteSlug,
    q,
    n: norm(q),
    c: r.confidence,                                   // verified | attributed | disputed
    real: realAuthorName(r),                           // who really said it (NOT answer.authorName — see template.js)
    // `credited` stays a SINGLE string: the Worker returns it verbatim as `misattributedTo`, so an
    // array here would be a breaking change for every /verify consumer. The primary false credit is
    // that string; any additional ones ride alongside in `creditedAlso`, omitted when there are none
    // so the index does not grow for the 580 single-credit records.
    // falseCredits, NOT primaryCredit: a Track A wave stamps creditedTo on every record it
    // harvested, so 38 verified/attributed pages shipped `credited` naming their own true author —
    // the Worker returns this field as `misattributedTo`, so the API asserted a misattribution the
    // page denies. See tools/credits.js; build-authors.js has excluded the same shape for months.
    credited: plain(credited),                          // who it's falsely credited to
    ...(fc.length > 1 ? { creditedAlso: fc.slice(1).map(plain) } : {}), // further false credits, if any
    credit: plain(creditLine(r)),                       // paste-ready CORRECT credit line (quote already implied)
    cite: plain((r.cite && r.cite.sourceCitation) || ''), // full authored Chicago citation (for a references slide)
    rights: (r.source && r.source.rights) || 'uncertain', // public-domain | in-copyright | uncertain (never blank, so machine consumers can gate)
    img: (buildImagePrompts(r)[0] || ''),               // context-grounded image direction (the "in context" one)
    u: `${ORIGIN}/who-said/${r.quoteSlug}/`,
  });
}

// ---- SONGS ----
// The /verify API could answer "who really said X?" and had no idea "who originally recorded X?"
// existed: this file read data/quotes only, so 37 song pages — with their own harvest/generate/audit
// pipeline — were invisible to the agent-facing surface that is the whole point of the API.
//
// Songs go in the SAME array, after the quotes, on purpose:
//  • The Worker fetches this file live (that is why it "auto-tracks the corpus without a Worker
//    redeploy"), and it matches on `n`. Emitting songs here makes them answerable IMMEDIATELY, with
//    no Worker deploy — the fields below are deliberately shaped to the existing contract.
//  • QUOTES ARE EMITTED FIRST AND THAT IS LOAD-BEARING. matchQuote() uses .find() for its exact
//    match, so on a collision the quote wins. Song titles are short ("War", "Fever", "Respect",
//    "Hurt") and a one-word query is far more likely to be a title than a quote — but where a real
//    quote shares the string, the primary corpus must not be displaced by a song.
//  • `t: 's'` is the discriminator. The deployed Worker ignores unknown fields, so it answers song
//    queries with the legacy field names (reallySaidBy = the original artist, misattributedTo = the
//    act mistaken for it — which map honestly enough to be useful before a redeploy). A Worker that
//    understands `t` returns properly-named song fields; see worker/src/index.js.
//
// rights is ALWAYS 'uncertain' for a song, never 'public-domain'. A song page states recording
// history and quotes no lyrics; the composition and every recording remain in copyright to their
// owners. A wrong "public-domain" is the costliest error this site can publish, and there is no
// per-song rights research behind these records to justify any other value.
const songEntries = [];
if (fs.existsSync(SONGS_DIR)) {
  for (const f of fs.readdirSync(SONGS_DIR)) {
    if (!f.endsWith('.json')) continue;
    let s; try { s = JSON.parse(fs.readFileSync(path.join(SONGS_DIR, f), 'utf8')); } catch (_) { continue; }
    const title = plain(s.title || '');
    const orig = plain((s.answer && s.answer.originalArtist) || (s.original && s.original.artist) || '');
    const credited = plain(s.creditedTo || '');
    const year = String((s.original && s.original.year) || (s.schema && s.schema.datePublished) || '');
    const writer = plain((s.original && s.original.writer) || '');
    if (!title || !orig) continue;
    // WHERE THE ORIGINAL WAS RELEASED UNDER A DIFFERENT TITLE, "<page title> was first recorded by
    // <original artist>" IS A FALSE SENTENCE. Roland Gerbeau recorded "La Mer" in 1945; the first
    // recording of the English "Beyond the Sea" was Harry James in 1947. The wave-s1 audit caught
    // exactly this welding in the FAQ JSON-LD, and it would have reappeared here — the API is a
    // second place that composes the same sentence from the same two fields.
    // schema.faqAnswer is the record's own authored answer for these cases; prefer it always.
    const recName = plain((s.schema && s.schema.recordingName) || title);
    const retitled = norm(recName) !== norm(title);
    const answer = plain((s.schema && s.schema.faqAnswer) || '')
      || `"${title}" was first recorded by ${orig}${year ? ` in ${year}` : ''}${credited ? `; ${credited}'s version is a cover` : ''}.`;
    songEntries.push({
      t: 's',                                            // discriminator: this is a SONG, not a quote
      slug: s.songSlug,
      q: title,                                          // the title — the unit of a song page
      n: norm(title),                                    // lookup key
      c: s.confidence,                                   // verified | attributed | disputed
      real: orig,                                        // who RECORDED IT FIRST
      credited,                                          // the cover act it is popularly credited to
      answer,                                            // the authored, safe one-sentence verdict
      ...(retitled ? { originalTitle: recName } : {}),   // the title the ORIGINAL was released under
      credit: retitled
        ? `${title} — originally recorded as "${recName}" by ${orig}${year ? ` (${year})` : ''}`
        : `${title} — first recorded by ${orig}${year ? ` (${year})` : ''}`,
      cite: `${title}. Written by ${writer || 'unknown'}. ${retitled ? `Originally recorded as "${recName}"` : 'First recorded'} by ${orig}${year ? `, ${year}` : ''}.`,
      rights: 'uncertain',
      img: '',
      u: `${ORIGIN}/who-recorded/${s.songSlug}/`,
      // song-specific, read by a `t`-aware Worker; harmlessly ignored by the current one
      year,
      writer,
      cover: plain((s.schema && s.schema.coverArtist) || credited),
      coverYear: String((s.schema && s.schema.coverYear) || ''),
    });
  }
}

// ---- WRITING AXIS (t:'w') — "who WROTE this song?" ----
// A writing-axis record answers a different question again: not who said it, not who recorded it
// first, but who WROTE it. Emitted here so /who-wrote/ pages are answerable by the /verify API and
// citable by answer engines — the same reason songs were added.
//
// SAFE FOR THE UN-UPGRADED WORKER. The deployed Worker has no t:'w' branch yet, so a 'w' entry falls
// through to the default (quote) branch, which maps real→reallySaidBy and credited→misattributedTo.
// `real` = the writer is TRUE ("really written by Carole King"). We deliberately OMIT `credited`:
// on a credit/contested page NOBODY is wrongly credited (the performer performed it), so leaving
// credited unset keeps misattributedTo null rather than publishing a false "misattributed to
// James Taylor". The writing-specific fields below are read by a t:'w'-aware Worker and ignored by
// the current one. Update + deploy the Worker's 'w' branch to return properly-named fields.
const writingEntries = [];
if (fs.existsSync(SONGS_DIR)) {
  for (const f of fs.readdirSync(SONGS_DIR)) {
    if (!f.endsWith('.json')) continue;
    let s; try { s = JSON.parse(fs.readFileSync(path.join(SONGS_DIR, f), 'utf8')); } catch (_) { continue; }
    if (!axesOf(s).includes('writing')) continue;
    const title = plain(s.title || '');
    const writer = plain((s.writing && s.writing.writer) || '');
    const performer = plain(s.creditedTo || '');
    if (!title || !writer) continue;
    const answer = plain((s.schema && s.schema.faqAnswer) || '')
      || `"${title}" was written by ${writer}${performer ? `; ${performer}'s recording is the version most people know` : ''}.`;
    writingEntries.push({
      t: 'w',                                            // discriminator: this is a WRITING-axis page
      slug: s.songSlug,
      q: title,
      n: norm(title),
      c: s.confidence,
      shape: s.shape || '',                              // credit | misbelief | contested
      real: writer,                                      // who WROTE it (maps to reallySaidBy on the legacy branch — true)
      writtenBy: writer,                                 // 'w'-aware field
      performedBy: performer,                            // the performer (correctly credited AS performer — NOT misattributed)
      answer,                                            // authored, safe one-sentence verdict
      credit: `${title} — written by ${writer}`,         // paste-ready CORRECT credit line
      cite: `${title}. Written by ${writer}.${performer ? ` Definitive recording by ${performer}.` : ''}`,
      rights: 'uncertain',                               // a song page quotes no lyrics; composition + recordings stay in copyright
      img: '',
      // canonical page: a dual-axis record lives at /who-recorded/ (recording owns the URL); a
      // writing-only record at /who-wrote/. The "who wrote X" answer is the same either way.
      u: axesOf(s).includes('recording') ? `${ORIGIN}/who-recorded/${s.songSlug}/` : `${ORIGIN}/who-wrote/${s.songSlug}/`,
    });
  }
}

const all = entries.concat(songEntries, writingEntries);
fs.writeFileSync(path.join(ROOT, 'verify-index.json'), JSON.stringify(all));
console.log(`  ✓ verify-index.json (${all.length} verdicts for the /verify API — ${entries.length} quotes + ${songEntries.length} songs + ${writingEntries.length} who-wrote)`);
