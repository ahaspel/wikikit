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
    return hit._knownAs && hit._knownAs.section ? "#section-" + hit._knownAs.section : "";
  }

  // Rank a set of Meilisearch hits into THE order both views show: title-match
  // tier (exact→first-word→word→prefix→substring→body-only), then more body
  // matches, then alpha.  Pure function of the hits, so the dropdown and the page
  // — which slice the same list — cannot differ.
  function rankHits(hits, q) {
    for (const h of (hits || [])) {
      h._titleRank = titleRank(h.title, q);
      h._titleMatches = ftCountMatches(h.title, q);
      h._knownAs = knownAs(h, q);
      if (h._knownAs) {
        h._titleRank = titleRank(h._knownAs.name, q);
        h._titleMatches = Math.max(1, h._titleMatches);
      }
      h._bodyMatches = ftCountMatches(h.body, q);
      h._matchCount = h._titleMatches + h._bodyMatches;
    }
    (hits || []).sort((a, b) =>
      (a._titleRank - b._titleRank)
      || ((b._bodyMatches || 0) - (a._bodyMatches || 0))
      || (a.title || "").localeCompare(b.title || ""));
    return hits || [];
  }

  // WHERE q occurs in text, compared as `fold` compares: [start, end) pairs in
  // the text as printed, so "aeneas" finds the six letters of "Æneas" and a
  // page can mark them.  The one matcher every snippet and highlight uses.
  const folded = new Map();                  // a character's fold, once each
  function findMatches(text, q) {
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
    let html = "", at = 0;
    for (const [start, end] of findMatches(text, q)) {
      html += escapeText(text.slice(at, start)) + `<mark>${escapeText(text.slice(start, end))}</mark>`;
      at = end;
    }
    return html + escapeText(text.slice(at));
  }

  // The words around one match (the first, unless given), marked.
  function snippet(text, q, before, after, match) {
    const m = match || findMatches(text, q)[0];
    if (!m) return "";
    const start = Math.max(0, m[0] - before), end = Math.min(text.length, m[1] + after);
    return (start > 0 ? "\u2026" : "") + markMatches(text.slice(start, end), q)
      + (end < text.length ? "\u2026" : "");
  }

  window.BritannicaSearch = { fold, titleRank, ftCountMatches, rankHits,
    hitTitle, hitAnchor, findMatches, markMatches, snippet };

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
            "volume", "page_start", "page_end", "article_type", "contributors", "known_as"],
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
          // The substring gate only applies to a TEXT query — a bare by:Name
          // has no q, and its match lives in the contributors field.
          .filter(h => !q
            || ftCountMatches(h.body, q) > 0 || ftCountMatches(h.title, q) > 0
            || knownAs(h, q))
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
