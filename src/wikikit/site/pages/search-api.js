// Shared Meilisearch client for full-text article search.
//
// Both index.html's main search typeahead and viewer.html's
// in-article typeahead call the same code path here.  Prior to
// extraction each page had its own inline ``runFulltext`` — duplicate
// logic with identical intent, which drifted: the plate-type
// exclusion fix landed in one file then had to be re-discovered and
// re-applied in the other.  Keeping the Meilisearch request body
// + post-filter in one place prevents recurrence of that class of
// drift.
//
// Usage:
//   const client = createSearchClient(MEILI_URL, MEILI_KEY);
//   const hits = await client.searchFulltext(q, {
//     limit: 8,
//     excludeFilenames: new Set(["alreadyShown.json", …]),
//     excludePlates: true,     // default
//   });
//
// Each hit is ``{title, filename, body}`` already post-filtered for
// substring match (case-insensitive) and caller-excluded filenames.
// Callers do their own rendering.

(function () {
  // ── Shared search matching + ranking ──────────────────────────────────
  // ONE fold + ONE title-rank used by BOTH the dropdown (typeahead.js) and the
  // full-results list (index.html), so they can never drift into two orderings.
  // Meilisearch itself accent-folds, so it RETURNS "ZÜRICH" for "zurich"; the
  // client must fold identically or it scores those hits 0 and buries/drops them.

  // Lowercased, diacritics stripped: "ZÜRICH" -> "zurich", so an un-accented
  // query matches an accented title/body.  Double quotes are DELIMITERS, not
  // content — `"battle of hastings"` is the documented exact-order syntax, and
  // Meilisearch reads it as a phrase, but this fold feeds the client-side
  // substring gate/ranking, where the literal `"` characters matched nothing
  // and every phrase-quoted query died at zero results.  Straight and curly
  // both fold away (bodies print curly).
  function fold(s) {
    return String(s || "").toLowerCase().normalize("NFD")
      .replace(/[̀-ͯ]/g, "").replace(/["“”]/g, "")
      .replace(/æ/g, "ae").replace(/œ/g, "oe");
  }

  // Match-quality tier for a title against a query (lower = better):
  //   0 exact title · 1 first word · 2 any word · 3 prefix · 4 substring in
  //   title · 5 not in title (body-only hit).  This is the whole ordering
  //   spec: exact title, then title-phrase/word, then partials, then text.
  function titleRank(title, q) {
    const t = fold(title), qf = fold(q);
    if (!qf) return 6;
    if (t === qf) return 0;
    const words = t.split(/[\s,.'’()\-]+/).filter(Boolean);
    if (words[0] === qf) return 1;
    if (words.includes(qf)) return 2;
    if (t.startsWith(qf)) return 3;
    if (t.includes(qf)) return 4;
    return 5;
  }

  // Count of folded, case-insensitive occurrences of q in text.
  function ftCountMatches(text, q) {
    const tf = fold(text), qf = fold(q);
    if (!tf || !qf) return 0;
    let n = 0, i = 0;
    while ((i = tf.indexOf(qf, i)) !== -1) { n++; i += qf.length; }
    return n;
  }

  // ── Several words, not side by side ──────────────────────────────────
  // A query is first a PHRASE.  Where an article has no such phrase, its words
  // are looked for one by one, unless they were put in quotation marks: those
  // are the documented way to ask for the exact order, and hold together here
  // too (`nottage "sir john"`).

  // Words a reader does not search for: neither asked for nor marked, unless
  // the query is made of nothing else.
  const MINOR = new Set(("a an and at by for from in into is it of on or the to was with").split(" "));
  const LETTER = /[\p{L}\p{N}]/u;

  // The terms of a query, folded: {text, prefix}; [] when it is one word or
  // one quoted phrase, which only the phrase can answer.  The last word may
  // be unfinished (a reader still typing), so it matches a word's beginning.
  function terms(q) {
    const all = [];
    String(q || "").replace(/[“”]/g, '"').split('"').forEach((part, i) => {
      if (i % 2) { if (fold(part).trim()) all.push({ text: fold(part).trim(), quoted: true }); return; }
      for (const w of fold(part).split(/[^\p{L}\p{N}]+/u)) if (w) all.push({ text: w });
    });
    if (all.length < 2) return [];
    const last = all[all.length - 1];
    last.prefix = !last.quoted;
    const major = all.filter(t => t.quoted || !MINOR.has(t.text));
    const seen = new Set();
    return (major.length ? major : all).filter(t => !seen.has(t.text) && seen.add(t.text));
  }

  // Where a term stands in folded text, whole words only.
  function termPlaces(plain, t, from, once) {
    const out = [];
    for (let i = plain.indexOf(t.text, from || 0); i !== -1; i = plain.indexOf(t.text, i + t.text.length)) {
      const end = i + t.text.length;
      if (i && LETTER.test(plain[i - 1])) continue;
      if (!t.prefix && end < plain.length && LETTER.test(plain[end])) continue;
      out.push([i, end]);
      if (once) break;
    }
    return out;
  }
  function holdsAll(text, ts) {
    const plain = fold(text);
    return ts.length > 0 && ts.every(t => termPlaces(plain, t, 0, true).length > 0);
  }

  // How a hit answers the query: "phrase", "words", or null (the server's
  // guesses at a misspelling, which nothing on the page could show).  Its
  // footnotes answer as its text does, but say so: `noteOf`.
  function answers(hit, q) {
    if (ftCountMatches(hit.body, q) > 0 || ftCountMatches(hit.title, q) > 0 || knownAs(hit, q)
        || (hit.notes || []).some(n => ftCountMatches(n, q) > 0)) return "phrase";
    return holdsAll([ownWords(hit), ...(hit.notes || [])].join(" \n "), terms(q)) ? "words" : null;
  }
  function ownWords(hit) {
    return [hit.title, ...(hit.known_as || []).map(k => k.name), hit.body].join(" \n ");
  }

  // The footnote a hit was found by, when its title and text do not answer the
  // query as well: {number, text}, the number as the page prints it.
  function noteOf(hit, q) {
    const notes = hit.notes || [];
    if (!notes.length || ftCountMatches(hit.body, q) || ftCountMatches(hit.title, q) || knownAs(hit, q)) return null;
    let i = notes.findIndex(n => ftCountMatches(n, q) > 0);
    const ts = terms(q);
    if (i < 0 && !holdsAll(ownWords(hit), ts)) {
      i = notes.findIndex(n => holdsAll(n, ts));
      if (i < 0) i = notes.findIndex(n => ts.some(t => termPlaces(fold(n), t, 0, true).length > 0));
    }
    return i < 0 ? null : { number: i + 1, text: notes[i] };
  }

  // The name a reader knows the article by, when the query is nearer that than
  // the title the book prints: "Livy" for LIVIUS, and the part that is he.
  function knownAs(hit, q) {
    let best = null, rank = Math.min(titleRank(hit.title, q), 5);
    for (const known of (hit.known_as || [])) {
      const r = titleRank(known.name, q);
      if (r < rank) { best = known; rank = r; }
    }
    return best;
  }

  // How a hit is headed and where it leads: the printed title, with the name
  // it was found by, and that name's own part of the article.
  function hitTitle(hit) {
    return (hit.title || "") + (hit._knownAs ? ` (${hit._knownAs.name})` : "");
  }
  function hitAnchor(hit) {
    if (hit._note) return "#fn-" + hit._note.number;
    return hit._knownAs && hit._knownAs.section ? "#section-" + hit._knownAs.section : "";
  }
  // What a hit shows under its title: the words around the match, and which
  // footnote they stand in if they are not the article's own.
  function hitSnippet(hit, q, before, after) {
    if (!hit._note) return snippet(hit.body || "", q, before, after, null, hit._words);
    return `<i>Note ${hit._note.number}:</i> ` + snippet(hit._note.text, q, before, after, null, hit._words);
  }

  // Rank a set of Meilisearch hits into THE order both views show: title-match
  // tier (exact→first-word→word→prefix→substring→all the words→body-only), then
  // more body matches, then alpha; then the articles that hold the words but not
  // the phrase, in the server's order (its words nearest together first).  Pure
  // function of the hits, so the dropdown and the page — which slice the same
  // list — cannot differ.
  const TITLE_WORDS = 4.5, BODY_WORDS = 6;
  function rankHits(hits, q) {
    const ts = terms(q);
    (hits || []).forEach((h, i) => {
      h._order = i;
      h._words = answers(h, q) === "words";
      h._titleRank = titleRank(h.title, q);
      h._titleMatches = ftCountMatches(h.title, q);
      h._knownAs = knownAs(h, q);
      h._note = noteOf(h, q);
      if (h._knownAs) {
        h._titleRank = titleRank(h._knownAs.name, q);
        h._titleMatches = Math.max(1, h._titleMatches);
      }
      h._bodyMatches = ftCountMatches(h.body, q);
      if (h._titleRank > TITLE_WORDS && holdsAll(h.title, ts)) {
        h._titleRank = TITLE_WORDS;
        h._titleMatches = 1;
      } else if (h._words) h._titleRank = BODY_WORDS;
      h._matchCount = h._titleMatches + h._bodyMatches
        + (h.notes || []).reduce((n, note) => n + ftCountMatches(note, q), 0);
    });
    (hits || []).sort((a, b) =>
      (a._titleRank - b._titleRank)
      || (a._titleRank === BODY_WORDS ? a._order - b._order : 0)
      || ((b._bodyMatches || 0) - (a._bodyMatches || 0))
      || (a.title || "").localeCompare(b.title || ""));
    return hits || [];
  }

  // WHERE q occurs in text, compared as `fold` compares: [start, end) pairs in
  // the text as printed, so "aeneas" finds the six letters of "Æneas" and a
  // page can mark them.  The one matcher every snippet and highlight uses.
  // With `words`, where its words stand (`terms`), each with its term's number.
  const folded = new Map();                  // a character's fold, once each
  function findMatches(text, q, words) {
    text = String(text || "");
    const qf = fold(q).trim();
    if (!qf) return [];
    let plain = "";
    const starts = [], ends = [];            // of the character each letter came from
    for (let i = 0; i < text.length;) {
      const ch = String.fromCodePoint(text.codePointAt(i)), after = i + ch.length;
      let f = folded.get(ch);
      if (f === undefined) folded.set(ch, f = fold(ch));
      if (!f && /\p{M}/u.test(ch) && ends.length) {   // a loose accent goes with its letter
        ends[ends.length - 1] = after;
      }
      for (let k = 0; k < f.length; k++) { starts.push(i); ends.push(after); }
      plain += f;
      i = after;
    }
    const found = [];
    if (words) {
      terms(q).forEach((t, k) => {
        for (const [a, b] of termPlaces(plain, t)) found.push([starts[a], ends[b - 1], k]);
      });
      found.sort((a, b) => a[0] - b[0] || b[1] - a[1]);
      return found.filter((m, i) => !i || m[0] >= found[i - 1][1]);
    }
    for (let i = plain.indexOf(qf); i !== -1; i = plain.indexOf(qf, i + qf.length)) {
      const start = starts[i], end = ends[i + qf.length - 1];
      // two letters of one ligature are one place in the text
      if (!found.length || start >= found[found.length - 1][1]) found.push([start, end]);
    }
    return found;
  }

  function escapeText(s) {
    return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // The text as HTML with every match marked.
  function markMatches(text, q) {
    return markPlaces(text, findMatches(text, q));
  }
  function markPlaces(text, places) {
    let html = "", at = 0;
    for (const [start, end] of places) {
      html += escapeText(text.slice(at, start)) + `<mark>${escapeText(text.slice(start, end))}</mark>`;
      at = end;
    }
    return html + escapeText(text.slice(at));
  }

  // The shortest stretch of the text holding every one of the words it has:
  // one match of each.
  function nearest(found) {
    const need = new Set(found.map(m => m[2])).size, last = new Map();
    let best = null;
    for (const m of found) {
      last.set(m[2], m);
      if (last.size < need) continue;
      const got = [...last.values()], from = Math.min(...got.map(x => x[0]));
      if (!best || m[1] - from < best.size) best = { size: m[1] - from, got: got };
    }
    return best ? best.got.sort((a, b) => a[0] - b[0]) : [];
  }

  // [from, to) around a match, with so many letters either side, cut at a space
  // so no word is halved.
  function around(text, m, before, after) {
    let from = Math.max(0, m[0] - before), to = Math.min(text.length, m[1] + after);
    if (from > 0 && !/\s/.test(text[from - 1])) {
      const gap = text.slice(from, m[0]).search(/\s/);
      from = gap < 0 ? m[0] : from + gap + 1;
    }
    if (to < text.length && !/\s/.test(text[to])) {
      const tail = text.slice(m[1], to).match(/^[\s\S]*(?=\s)/);
      to = tail ? m[1] + tail[0].length : m[1];
    }
    return [from, to];
  }

  // The words where they stand nearest together, each with a few words around
  // it, the gaps between marked with an ellipsis.
  function wordsSnippet(text, q, before, after) {
    const parts = [], found = findMatches(text, q, true);
    for (const m of nearest(found)) {
      const [from, to] = around(text, m, before, after);
      const p = parts[parts.length - 1];
      if (p && m[0] - p[2] <= before + after) { p[1] = to; p[2] = m[1]; }
      else parts.push([from, to, m[1]]);
    }
    return parts.map(([from, to], i) => (from > 0 && !i ? "\u2026" : "")
      + markPlaces(text.slice(from, to), found.filter(m => m[0] >= from && m[1] <= to)
        .map(m => [m[0] - from, m[1] - from]))
      + (to < text.length ? "\u2026" : "")).join(" ");
  }

  // The words around one match (the first, unless given), marked; with
  // `words`, around the query's words where they stand nearest together.
  function snippet(text, q, before, after, match, words) {
    if (words) return wordsSnippet(String(text || ""), q, before, after);
    const m = match || findMatches(text, q)[0];
    if (!m) return "";
    const [start, end] = around(text, m, before, after);
    return (start > 0 ? "\u2026" : "") + markMatches(text.slice(start, end), q)
      + (end < text.length ? "\u2026" : "");
  }

  window.BritannicaSearch = { fold, titleRank, ftCountMatches, terms, answers, rankHits,
    hitTitle, hitAnchor, hitSnippet, findMatches, markMatches, snippet };

  function createSearchClient(meiliUrl, meiliKey) {
    async function searchFulltext(q, options) {
        options = options || {};
        // ONE default limit so the dropdown and the page fetch the SAME hit set
        // (the dropdown just renders fewer rows).
        const limit = options.limit || 50;
        const excludeFilenames = options.excludeFilenames || new Set();
        const excludePlates = options.excludePlates !== false;  // default true
        // by:Name — a contributor restriction.  The server has no substring
        // filter operator, so the restriction is a client post-filter on the
        // hit's own contributors field (retrieved below).  A BARE by:Name (no
        // query text) instead SEARCHES the contributors attribute — an empty-q
        // placeholder search would return arbitrary documents and the
        // post-filter would sieve a meaningless page.
        const by = options.by || null;
        const body = {
          q: q || by || "",
          limit: limit,
          matchingStrategy: "all",
          // Full display set so BOTH views render straight from the hit — no
          // second source needed.
          attributesToRetrieve: ["id", "title", "filename", "body", "body_start",
            "volume", "page_start", "page_end", "article_type", "contributors", "known_as", "notes"],
        };
        // Plates inherit their parent article's title, so without this filter
        // searching "SHIPBUILDING" returns the main article plus its plate
        // duplicates.  Any caller filter (vol:N etc.) is AND-ed on.
        const clauses = [];
        if (excludePlates) clauses.push('NOT article_type = "plate"');
        if (options.filter) clauses.push(options.filter);
        if (clauses.length === 1) body.filter = clauses[0];
        else if (clauses.length > 1) body.filter = clauses;
        if (by && !q) body.attributesToSearchOn = ["contributors"];
        const resp = await fetch(
          `${meiliUrl}/indexes/@@search_index|js@@/search`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Authorization": `Bearer ${meiliKey}`,
            },
            body: JSON.stringify(body),
          });
        const data = await resp.json();
        return (data.hits || [])
          // The gate only applies to a TEXT query — a bare by:Name
          // has no q, and its match lives in the contributors field.
          .filter(h => {
            const how = q ? answers(h, q) : "phrase";
            h._words = how === "words";
            h._note = q ? noteOf(h, q) : null;
            return how !== null;
          })
          .filter(h => !by || fold(h.contributors || "").includes(fold(by)))
          .filter(h => !excludeFilenames.has(h.filename));
    }

    // THE one entry point both views call.  The dropdown renders
    // `.slice(0, N)` of exactly this list; the page renders all of it — so
    // they are the same results in the same order, by construction.
    async function rankedSearch(q, options) {
      return rankHits(await searchFulltext(q, options), q);
    }

    return { searchFulltext, rankedSearch };
  }
  window.createSearchClient = createSearchClient;
})();
