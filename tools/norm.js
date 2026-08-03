'use strict';
/*
 * norm.js — the ONE match-normalizer, shared the way tokens.js shares the palette and
 * slugify.js shares the URL contract.
 *
 * It reduces a quote/title to a bare comparison key: lowercase, quote characters DELETED,
 * every other punctuation run collapsed to a single space. Used wherever two spellings of the
 * same line have to be recognised as the same line:
 *   • workflows/prep-wave.js   — match a dossier to its batch item via meta.ogTitle
 *   • workflows/prep-songs.js  — same, for the song pipeline
 *   • tools/build-verify.js    — the `n` lookup key in verify-index.json, which the /verify
 *                                Worker matches incoming queries against
 *
 * WHY IT IS SHARED. Three hand-synced copies drifted into the same bug and it cost a record.
 * Quote/apostrophe ENTITIES must normalize exactly like their literal characters — DELETED, not
 * spaced. Agents write ogTitle in either form (house style is entities, but most emit ASCII), and
 * the generic `&[a-z]+;` → ' ' rule is right for &ndash;/&mdash;/&middot; and wrong for &rsquo;:
 * it turned "don&rsquo;t" into "don t" while a literal "don't" became "dont", so the two forms of
 * the SAME character could never match. r29 lost a complete, correct record that way — the Burke/
 * Santayana "doomed to repeat it" dossier was reported as an unmatched stub and would have shipped
 * the wave 39/40. Delete the quote entities FIRST, then let the generic rule handle the rest.
 *
 * NOT the same function as the two runtime normalizers, and they are deliberately left alone:
 * `normQ` in worker/src/index.js and `norm()` inside build-check.js's PAGE_SCRIPT both run outside
 * Node (no require) and normalize USER-TYPED queries, which arrive as literal characters, never as
 * entities. They carry no entity rule at all, so they already agree with this one on real input.
 */

// Quote/apostrophe entities, deleted to match the literal-character rule below.
const QUOTE_ENTITIES = /&(?:rsquo|lsquo|apos|quot|ldquo|rdquo|#8216|#8217|#39|#34);/g;

const norm = (s) => String(s).toLowerCase()
  .replace(QUOTE_ENTITIES, '')
  .replace(/[’‘`"“”']/g, '')
  .replace(/&[a-z]+;/g, ' ')   // &ndash; &mdash; &middot; — genuine separators
  .replace(/[^a-z0-9]+/g, ' ')
  .trim()
  .replace(/\s+/g, ' ');

module.exports = { norm };
