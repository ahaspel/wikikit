"""The sole link resolver: a NAME → EB article.  Shared by the classified-TOC
topic population AND the inline-xref resolution (Phase 5.4) — one resolver, no
forks (docs/xref_resolution_strategy.md, [[project_resolver_consolidation]]).

It does three separable things, each its own method so a caller can use some or
all:
  1. ``resolve_section``  — section links (`§` / `#` / a bare section-title), an
     essentially separate pass;
  2. ``candidates``       — propose the tightest non-empty candidate bag (FILL);
  3. ``fish``             — pick one from a bag (the fisher).
``resolve`` orchestrates all three with the topic policy (kind gates, feature-kind
broadening); the recall primitives themselves live in ``NameIndex``, so these are
thin policies over shared primitives, not forks.

Callers differ only in the disambiguation context: topics pass ``want`` (a bucket
kind), ``ctx`` (bucket words) and ``path`` (the bucket trail); xrefs pass ``prose``
(the text around the reference) and leave ``want`` empty — the kind gates are then
inert (``want`` falsy → ``_kind_ok`` True, ``_BROADEN_KINDS`` never matches).

Lifted from ``populate_classified_toc.build_resolver``; ``resolve`` is behaviour-
preserving (topic path byte-identical), with ``prose`` threaded into the fisher.
"""
import json
import re

from wikikit.corpora import current_corpus
from wikikit.markers import collapse_links, markers_to_text, strip_marker_tokens
from pathlib import Path

from wikikit.export.sections import match_section
from wikikit.xrefs.normalizer import normalize_xref_target
from wikikit.xrefs.scoring import find_fuzzy_match
from wikikit.xrefs.disambiguation import (
    body_opening, kind_qualifies, lead_kind, pick_by_kind)
from wikikit.embeddings import LeadEmbeddings, build_cache
from wikikit.topic_fisher import Fisher
from wikikit.name_index import (
    NameIndex, _FURNITURE, _TOK, content, fold, wordset_f)
from wikikit.util.strings import fold_accents

# Nobiliary/patronymic particles: they ride with the SURNAME in a personal name
# (`Charles de Rémusat` -> RÉMUSAT), so they are never a given-name token.  EB
# drops them when it inverts, which is why containment on them fails.
_PARTICLES = frozenset({
    "DE", "DU", "DES", "DELLA", "DELLE", "DI", "DA", "DAL", "VON", "VAN",
    "DER", "DEN", "TER", "TEN", "LA", "LE", "LES", "EL", "AL", "IBN", "BIN",
})

# Nobiliary RANKS — packaging that precedes a name and is never its head.
#
# Deliberately NOT folded into `_FURNITURE` or `_PARTICLES`, and this is the
# whole reason the set exists separately: EB has real ARTICLES titled BARON,
# COUNT, DUKE, EARL, MARQUESS, VISCOUNT, PRINCE, CARDINAL, and `content()` uses
# `_FURNITURE` to build the wordset those titles are matched ON.  Putting ranks
# there would empty their content and break the bindings that are CORRECT —
# PEERAGE citing "baron" means exactly the BARON article, 54 such resolutions.
#
# Used for exactly one decision, below: whether a reference's FIRST word is its
# head.  Nothing else reads it.
_RANKS = frozenset({
    "MARQUIS", "MARQUISE", "MARQUESS", "MARCHIONESS",
    "COUNT", "COMTE", "COMTESSE", "COUNTESS", "GRAF",
    "DUC", "DUKE", "DUCHESS", "DUCHESSE", "HERZOG",
    "EARL", "BARON", "BARONNE", "BARONESS", "FREIHERR",
    "VISCOUNT", "VICOMTE", "VICOMTESSE",
    "LORD", "LADY", "PRINCE", "PRINCESS", "PRINCESSE",
    "CARDINAL", "CHEVALIER", "SEIGNEUR", "DON", "DONNA", "SIEUR",
})


def _head_is_packaging(name: str) -> bool:
    """True when a reference's FIRST word is a rank or particle, not its head.

    `MARQUIS DE GROUCHY`, `DE LA BOUILLERIE`, `MARQUISE DE LA ROCHEJAQUELEIN` —
    the words that identify the person come later, so a rung keyed on the FIRST
    word is keyed on nothing.
    """
    ws = [w.upper() for w in _TOK.findall(fold(name or ""))]
    # A ONE-WORD reference is its own head: `BARON`, `COMTE`, `POPE` name the
    # articles about those titles, and there is no name after the word for the
    # word to be packaging FOR.  (Harmless today — a bare rank matches at
    # `exact` and never reaches this rung — but the predicate should be true on
    # its own terms, not by luck of call site.)
    return len(ws) > 1 and (ws[0] in _RANKS or ws[0] in _PARTICLES)

ARTICLES_INDEX = current_corpus().derived("articles", "index.json")
ARTS_DIR = ARTICLES_INDEX.parent
SECTION_INDEX = current_corpus().derived("classified_section_index.json")
CLASSIFIED_TOC = current_corpus().derived("classified_toc.json")
# Hand-adjudicated resolutions live in the book's `xref_adjudications.json`.  The
# corpus is static, so a ruling there is permanent.  Accreted as cases are found
# (like the corrections file) — there is no systematic enumeration.  ONLY
# `by: user` entries resolve: model verdicts in the same file are regression
# fixtures, and must never become policy.

# The trusted-xref ladder runs the fill rungs in two tiers over BOTH the target
# and the display name: every full-containment rung on either name before any
# partial-match recovery rung — a tight display match beats a loose target one.
_XREF_NAMED = ("exact", "alt", "fold")      # the title, or another name of it, entire
_XREF_TIGHT = ("exact", "alt", "fold", "subset", "superset")
# EB's OWN cue (`q.v.`) asserts the target is an EB article, so a loose rung may
# still bind.  An EMBEDDED wikilink asserts nothing of the sort — it points into
# Wikisource's namespace (DNB entries, scripture, standalone works), and ~59% of
# the ones that reach a loose rung name something EB never covered.  `firstword`
# ("any title CONTAINING the name's first word") then matches a given-name-first
# citation against a surname-first EB title — JOHN VENN -> McADAM, JOHN LOUDON.
# So embedded links get the safe canonicalizations only, and abstain otherwise.
_XREF_LOOSE = ("firstword", "fuzzy")
_XREF_LINK_LOOSE = ("fuzzy",)

# Returned by `_xref_pass` when the reference names the SOURCE article itself:
# a terminal abstain, distinct from "this rung found nothing, try the next".
_SELF = object()

# A2 broadening (reach past the exact collision to a leading-token candidate) is
# safe ONLY where the bucket wants a PHYSICAL FEATURE filed as a variant of the
# bare name — Zürich → ZÜRICH, LAKE OF.  Bucket-only; inert for xrefs (no want).
_BROADEN_KINDS = {"lake", "river", "mountain", "island"}
# A peerage topic ('Bristol, 2nd earl of') must land on a biographical title, not
# the bare toponym; a person/tribe bucket never binds a clear place article.
_PEERAGE = re.compile(
    r",\s*(?:\d+(?:st|nd|rd|th)\s+)?(?:earl|baron|viscount|marquess|marquis|duke|"
    r"duchess|countess|count|comte|comtesse|lord|lady|baronet|prince|princess|"
    r"landgrave|margrave)\b", re.I)
_PICK_PLACE = {"town", "city", "division", "lake", "river", "mountain", "island"}
_WANT_PLACE = {"division", "town", "lake", "river", "mountain", "island"}
_OR_SPLIT = re.compile(r"\s+or\s+", re.I)
_PAREN_RE = re.compile(r"\s*\(([^)]*)\)")
_SECT_RE = re.compile(r"^(.*?)[\s,(]*§+\s*(.+?)[\s).]*$")
# ``BIBLE (KING JAMES)/EXODUS: 4:27`` — a scripture ref whose target is the EB1911
# entry for that book (``EXODUS`` / ``EXODUS, BOOK OF`` / ``EXODUS, THE``).
_BIBLE_REF_RE = re.compile(r"^BIBLE\b.*?/([A-Z][A-Z\s]+?)(?:\s*[:#]|$)", re.IGNORECASE)


def _art_norm(s: str) -> str:
    s = fold_accents(s.upper())
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    return " ".join(s.split())


def load_section_index() -> dict[str, list]:
    """Unique section titles -> [filename, slug, article_title].  Cached;
    built once from the article files' `sections` when missing."""
    if SECTION_INDEX.exists():
        try:
            return json.loads(SECTION_INDEX.read_text(encoding="utf-8"))
        except Exception:
            pass
    from collections import defaultdict
    from wikikit.export.corpus import load_corpus
    bucket: dict[str, set] = defaultdict(set)
    # Total load: a silently skipped article used to shrink this index for the
    # WHOLE run — fewer resolvable section links, no signal that it happened.
    payloads, _ = load_corpus(ARTS_DIR, require=())
    for fn, d in payloads.items():
        for s in d.get("sections") or []:
            if isinstance(s, dict) and (s.get("title") or "").strip():
                bucket[_art_norm(s["title"])].add(
                    (fn.name, s.get("slug", ""), d.get("title", "")))
    uniq = {k: list(next(iter(v))) for k, v in bucket.items() if len(v) == 1}
    try:
        SECTION_INDEX.write_text(json.dumps(uniq, ensure_ascii=False),
                                 encoding="utf-8")
    except Exception:
        pass
    return uniq


def load_topic_map() -> dict[str, set]:
    """filename -> {top-level category names} off the classified TOC — the
    see-tier's source-topic filter.  Empty when the TOC isn't built yet (every
    see/cf reference then abstains, the untrusted tier's safe default)."""
    try:
        d = json.loads(CLASSIFIED_TOC.read_text(encoding="utf-8"))
    except Exception:
        return {}
    tm: dict[str, set] = {}

    def _walk(cat, node):
        for art in node.get("articles", []):
            fn = art.get("filename")
            if fn:
                tm.setdefault(fn, set()).add(cat)
        for ch in node.get("children", []):
            _walk(cat, ch)

    for cat in d.get("categories", []):
        # The category is itself a bucket: an undivided one carries its articles
        # directly ("Sports and Pastimes" — 264 articles, 0 subsections).
        # Entering only through `subsections` left all of them out of the topic
        # map, so every see/cf reference in them abstained for want of a category
        # they in fact have.
        _walk(cat["name"], cat)
        for sub in cat.get("subsections", []):
            _walk(cat["name"], sub)
    return tm


def _clean_prose(t: str) -> str:
    """Marker stream -> plain prose: links to their display, markers out,
    whitespace collapsed.  What the fisher should embed.

    A `\\x01PAGE:N\\x01` strip lived here too; page position no longer enters the
    stream, so it swept nothing ([[project_page_position_out_of_band]])."""
    # Links collapse through the shared `collapse_links`, not a local regex —
    # the `([^«]*)` spelling this had failed on any marked-up display and left
    # the whole marker in the fisher's prose (and an «XL»'s URL leaked through
    # the token strip as bare text).
    t = collapse_links(t)
    t = strip_marker_tokens(t, "")
    return re.sub(r"\s+", " ", t).strip()


def prose_window(body: str, surface: str, radius: int = 140) -> str:
    """The prose around one reference — the xref path's disambiguation
    context (docs/xref_resolution_strategy.md: context = PROSE, not bucket)."""
    i = body.find(surface)
    if i < 0:
        return _clean_prose(surface)
    return _clean_prose(body[max(0, i - radius): i + len(surface) + radius])


def _topic_alternates(raw: str) -> list:
    """A name's own alternate spellings: 'Agaiambo or Agaumbu' -> both;
    'Afars (Danakil)' -> 'Afars' and 'Danakil'.  Recall only."""
    m = _PAREN_RE.search(raw)
    outs = [_PAREN_RE.sub("", raw).strip()]
    if m:
        outs.append(m.group(1).strip())
    for part in outs[:]:
        if _OR_SPLIT.search(part):
            outs.extend(p.strip() for p in _OR_SPLIT.split(part))
    seen, uniq = set(), []
    for o in outs:
        if o and o.lower() not in seen:
            seen.add(o.lower())
            uniq.append(o)
    return uniq


# A TRAILING parenthetical on a reference target is the source's own
# DISAMBIGUATOR — "Down (hill)", "Order (architecture)", "Alexandria (Egypt)".
# Distinct from `_topic_alternates`, which reads a parenthetical as an alternate
# SPELLING for recall ("Afars (Danakil)"): that answers "what else might this be
# called", this answers "which of the same-named articles is meant".  Both are
# true of parentheses, and conflating them would make one wrong.  TRAILING only —
# a mid-string paren belongs to a path form ("Bible (King James)/1 John#3:12")
# and names nothing.  Recognition only: the qualifier is CARRIED to the picker,
# never used to trim the name the fill searches on (fill dumb, fish smart).
_QUALIFIER_RE = re.compile(r"\s*\(([^)]*)\)\s*$")


def _qualifier_of(name: str) -> str | None:
    """The source-stated disambiguator on a reference name, or None."""
    m = _QUALIFIER_RE.search(name or "")
    q = m.group(1).strip() if m else ""
    return q or None


class LinkResolver:
    """Build once over the exported corpus; resolve many names."""

    def __init__(self, aliases: bool = False, *, article_index=None,
                 embeddings=None, section_index=None, openings=None):
        """Production callers pass nothing: the index, the section index and the
        embedding cache are read off the exported corpus.

        The keyword args are a TEST SEAM (the ``body_override`` pattern) — pass an
        in-memory ``article_index`` (rows of ``filename``/``title``/
        ``article_type``), an ``embeddings`` stub, a ``section_index`` and an
        ``openings`` map (filename → body opening) to exercise the resolution
        policy on a handful of articles instead of the 37k corpus."""
        if article_index is None:
            article_index = json.loads(ARTICLES_INDEX.read_text(encoding="utf-8"))
        self._openings = openings or {}
        self._rows, self._people = article_index, None    # lazy: a book of lives
        book = current_corpus()
        #: what the book's own references mean (`Corpus.cite_index`)
        self.cited = (book.cite_index(article_index) if book.cite_index
                      else lambda name, self_fn: None)
        #: its last word on a transcriber's link (`Corpus.settle_link`)
        self.settle = book.settle_link(article_index) if book.settle_link else None
        #: articles that belong together (`Corpus.companions`)
        self.companions = book.companions(article_index) if book.companions else {}
        arts = [e for e in article_index if e.get("article_type") == "article"]
        # The shared FILL substrate — word-set / fold / subset / first-word / fuzzy.
        self.idx = NameIndex(arts)
        # Alias overlay (the book's `alias_sources`): opt-in, so the
        # topic path stays byte-identical.  The xref path enables it — the reach
        # the retired resolver.py cascade had, kept by the sole resolver.
        if aliases:
            self._overlay_aliases()
        self.title_by_fn = self.idx.title_by_fn
        self.section_index = load_section_index()
        # "RUSSIAN LITERATURE" keyed by last word -> [(prefix, fn, title)], so an
        # "X § Literature" ref can find a DEDICATED "{demonym} Literature" article.
        self.tail_arts: dict[str, list] = {}
        for e in article_index:
            if e.get("article_type") != "article":
                continue
            parts = e["title"].split()
            if len(parts) >= 2:
                self.tail_arts.setdefault(_art_norm(parts[-1]), []).append(
                    (_art_norm(" ".join(parts[:-1])), e["filename"], e["title"]))
        self._sec_cache: dict[str, list] = {}
        self._open_cache: dict[str, str] = {}
        self._topic_map: dict[str, set] | None = None    # lazy: see-tier only
        self._adjudged: dict | None = None               # lazy: hand rulings
        # Embeddings for the fisher's semantic rung (built once, cached; regenerable).
        try:
            _emb = LeadEmbeddings.load()
        except Exception:
            build_cache()
            _emb = LeadEmbeddings.load()
        self._emb = _emb          # also the see-tier cosine backstop's substrate
        self.fisher = Fisher(_emb, self._opening)

    def _overlay_aliases(self):
        """Merge the book's alias maps (``Corpus.alias_sources``, in order): each
        alias inherits its canonical title's article (recall only)."""
        merged: dict[str, str] = {}
        for source in current_corpus().alias_sources:
            merged.update(source())
        # Two aliases can share one normalized key while naming DIFFERENT
        # articles — `Alfred Stevens` is both `STEVENS, ALFRED (PAINTER)` and
        # `(SCULPTOR)`; `Pyrénées Orientales` reaches both `PYRÉNÉES-ORIENTALES`
        # and `PYRENEES`.  `add_alias` is first-writer-wins, so whichever the
        # merge happened to reach first would quietly own the name and the other
        # would bind nothing.  An alias that names two articles names neither:
        # abstain, and let the pickers work from the real titles.  9 keys.
        bound: dict[str, tuple[str, str]] = {}
        ambiguous: set[str] = set()
        for alias, canonical in merged.items():
            cands = self.idx.by_norm.get(normalize_xref_target(canonical))
            if not cands:
                continue
            key = normalize_xref_target(alias)
            prior = bound.get(key)
            if prior is not None and prior[1] != cands[0][0]:
                ambiguous.add(key)
                continue
            bound[key] = (alias, cands[0][0])
        for key, (alias, fn) in bound.items():
            if key not in ambiguous:
                self.idx.add_alias(alias, fn)

    # -- small readers -------------------------------------------------------
    def _article_sections(self, fn: str) -> list:
        if fn not in self._sec_cache:
            try:
                d = json.loads((ARTS_DIR / fn).read_text(encoding="utf-8"))
                self._sec_cache[fn] = [s for s in d.get("sections") or []
                                       if isinstance(s, dict)]
            except Exception:
                self._sec_cache[fn] = []
        return self._sec_cache[fn]

    def _opening(self, fn: str) -> str:
        if fn in self._openings:
            # the ``openings`` test seam — until 2026-11-08 stored and never read
            return self._openings[fn]
        if fn not in self._open_cache:
            try:
                d = json.loads((ARTS_DIR / fn).read_text(encoding="utf-8"))
                self._open_cache[fn] = body_opening(d.get("body", ""))
            except Exception:
                self._open_cache[fn] = ""
        return self._open_cache[fn]

    def _resolve_plain(self, raw: str):
        """name -> (filename, title): exact title, then find_fuzzy_match.  None
        for an unresolved name OR an undisambiguated collision."""
        n = normalize_xref_target(raw)
        cands = self.idx.by_norm.get(n)
        if cands:
            return cands[0] if len(cands) == 1 else None
        fn = self.idx.fuzzy(raw)
        return (fn, self.title_by_fn[fn]) if fn else None

    def _res(self, fn, disambig=None):
        title = self.title_by_fn[fn]
        d = {"target": title, "display": title, "filename": fn}
        if disambig:
            d["disambig"] = disambig
        return d

    # -- folded-in xref target forms (Bible ref, colon-suffix) --------------
    def _try_bible(self, name: str):
        """`BIBLE (KING JAMES)/EXODUS: …` -> the EB entry for that book."""
        m = _BIBLE_REF_RE.match(normalize_xref_target(name))
        if not m:
            return None
        book = m.group(1).strip().upper()
        for variant in (book, f"{book}, BOOK OF", f"{book}, THE"):
            cands = self.idx.by_norm.get(normalize_xref_target(variant))
            if cands:
                return self._res(cands[0][0], "bible")
        return None

    def _resolve_colon(self, name: str, self_fn: str = None, *, whole_article: bool = False):
        """Normalized section-suffix form ``ARTICLE: SECTION`` (a `#section` target
        that normalize_xref_target rewrote to `: `).  Empty base = a same-article
        section (the xref caller supplies ``self_fn``).  ``whole_article`` (the
        xref path) lands an unprinted section on its article; the topic path
        keeps colon forms inert."""
        target = normalize_xref_target(name)
        if ": " not in target:
            return None
        base, _, suffix = target.rpartition(": ")
        base, suffix = base.strip(), suffix.strip()
        if not suffix:
            return None
        if not base:
            # a heading the article HAS, else no anchor (and so no self-link):
            # SARTHE's "#Le Mans" bound SARTHE#le-mans, a heading it lacks
            # (58 links on 2026-11-04)
            return ({"target": name, "display": suffix.title(),
                     "filename": self_fn, "anchor": self.section_of(self_fn, suffix)} if self_fn else None)
        qual = _qualifier_of(base)
        xm = None
        if whole_article and qual:
            # A Wikisource page name's qualifier — `Senegal (colony)`, `Athens
            # (Greece)`, `Gregory (Popes)` — is the wiki's, not EB1911's; our
            # titles carry none.  The bare name, EXACT, comes before any fuzzy
            # reading of the whole string, which can bind the qualifier word
            # itself (`Senegal (colony)` -> COLONY).  Among its homonyms the
            # heading picks; failing that, the qualifier does — through the
            # fisher, taken only when the QUALIFIER decided (as `_xref_pass`'s
            # widened bag): GREGORY "the name of sixteen popes", not the Scottish
            # family, for `Gregory (Popes)/Gregory XII`, whose popes print no
            # per-pope heading.
            bare = _QUALIFIER_RE.sub("", base).strip()
            xm = self._exact_at_heading(bare, suffix)
            if not xm:
                hits = self.idx.by_norm.get(normalize_xref_target(bare)) or []
                if len(hits) > 1:
                    fn, title, method = self.fish(bare, hits, qualifier=qual,
                                                  want_kind=lead_kind(qual))
                    if fn and method in ("qualifier", "qualifier-kind"):
                        xm = (fn, title)
        # EXACT: the name's one title, or the homonym its heading or qualifier
        # picked — not a fuzzy reading of the base.
        exact = bool(xm) or bool(xm := self._exact_at_heading(base, suffix))
        if not xm:
            xm = self._resolve_plain(base)
        if not xm:
            return None
        xfn, xdisp = xm
        sec = match_section(self._article_sections(xfn), suffix, aggressive=True)
        if sec:
            sl, t = sec.get("slug", ""), sec.get("title", "")
            tc = re.sub(r"^[ivxlc]+\.\s*", "", t, flags=re.I).strip("—. ")
            return {"target": f"{xdisp}#{sl}", "display": f"{xdisp} — {tc}",
                    "filename": xfn, "anchor": sl}
        if whole_article and exact:
            # EXACT title only — with no heading to confirm it, a fuzzy base is
            # a guess (EGYPT's `Ds#Egyptian` fuzzed to D).
            # The article named, at a heading it does not print: the ARTICLE, as
            # `subpage_target` promises.  Returning nothing sent the reference on
            # down the ladder to fuzzy-match its display word — UNITED KINGDOM's
            # `{{11link|English|England#Inhabitants}}` bound ENGLISH LANGUAGE,
            # `Indian|India#Inhabitants` INDIAN ARCHITECTURE, and
            # `Scottish|Scotland#Inhabitants` nothing at all.  When the article is
            # the referring one, `_xref_pass` reads the anchorless self-match as
            # the terminal abstain (SENEGAL's `native|Senegal (colony)#
            # Inhabitants`, which bound COLONY).
            return {"target": xdisp, "display": xdisp, "filename": xfn, "anchor": None}
        return None

    def _exact_at_heading(self, name: str, heading: str):
        """The exact-title hit for ``name`` — the only one, or, among homonyms,
        the only one that prints ``heading``.  An address names its heading, and
        the heading tells the homonyms apart: `Rome#Republic` is the history
        article, not the town in New York; `China#History` the country, not the
        porcelain; `Senegal (colony)#Inhabitants` the colony, not the river.
        A collision none or several of them answer stays unresolved here."""
        hits = self.idx.by_norm.get(normalize_xref_target(name)) or []
        if len(hits) > 1:
            hits = [h for h in hits
                    if match_section(self._article_sections(h[0]), heading, aggressive=True)]
        return hits[0] if len(hits) == 1 else None

    def section_of(self, fn: str, heading: str):
        """The slug of ``fn``'s section that ``heading`` names, or None — the
        heading the book prints after a cross-reference's name ("see MEXICO:
        History").  The precise tier (a tie abstains): a cited book after an
        author's name must not land on a heading that merely resembles it."""
        sec = match_section(self._article_sections(fn), heading)
        return (sec.get("slug") or None) if sec else None

    def resolve_cited(self, name: str, self_fn: str):
        """The book's own reference -> (filename, section slug): the part it
        names where the article has one, else the article; (None, None) for a
        name the book has no article for, or for this article and no part."""
        found = self.cited(name, self_fn)
        fn, part = found if isinstance(found, tuple) else (found, None)
        slug = None
        if fn and part:
            slug = next((s["slug"] for s in self._article_sections(fn)
                         if s.get("title") == part), None)
        return (None, None) if fn == self_fn and slug is None else (fn, slug)

    def resolve_person_named(self, clue: str, self_fn: str):
        """Whose life a clue names (`xrefs.people`) -> (filename, the words of
        it that are the name), or (None, None)."""
        if self._people is None:
            from wikikit.xrefs.people import PeopleIndex
            marked = {v for c in current_corpus().reference_cues for v in c.volumes}
            self._people = PeopleIndex(self._rows, self._plain_text, frozenset(marked))
        m = re.search(r" \[(\d+)-(\d+)\]$", clue)
        volumes = tuple(range(int(m[1]), int(m[2]) + 1)) if m else ()
        return self._people.find(clue[:m.start()] if m else clue, self_fn, volumes)

    def _plain_text(self, fn: str) -> str:
        d = json.loads((ARTS_DIR / fn).read_text(encoding="utf-8"))
        return markers_to_text(d.get("body", ""))

    # -- 1. sections (a separate pass) --------------------------------------
    def _resolve_sect(self, raw: str):
        """`X § Y` -> a DEDICATED `{demonym} Y` article (Russia § Lit -> RUSSIAN
        LITERATURE), else Y as a SECTION of X.  None -> fall back to the bare X."""
        m = _SECT_RE.match(raw)
        if not m:
            return None
        x = m.group(1).strip().rstrip(",(").strip()
        y = m.group(2).strip()
        xn, yn = _art_norm(x), _art_norm(y)
        if not (xn and yn):
            return None
        for pre, fn, title in self.tail_arts.get(yn, []):     # a dedicated article
            if pre and (pre.startswith(xn) or xn.startswith(pre)
                        or (len(pre) >= 4 and len(xn) >= 4 and pre[:4] == xn[:4])):
                return {"target": title, "display": title, "filename": fn}
        xm = self._resolve_plain(x)                           # else a section OF X
        if xm:
            xfn, xdisp = xm
            sec = match_section(self._article_sections(xfn), y, aggressive=True)
            if sec:
                sl, t = sec.get("slug", ""), sec.get("title", "")
                tc = re.sub(r"^[ivxlc]+\.\s*", "", t, flags=re.I).strip("—. ")
                return {"target": f"{xdisp}#{sl}", "display": f"{xdisp} — {tc}",
                        "filename": xfn, "anchor": sl}
        return None

    def _section_post(self, raw: str, ctx: set):
        """The post-fill section forms: a raw ``#anchor``, then the name IS a
        unique section-title whose article's words are present in ``ctx``."""
        if "#" in raw:
            base, anchor = raw.split("#", 1)
            bm = self._resolve_plain(base)
            if bm:
                bfn, bdisp = bm
                # the article's heading the fragment names, else the article
                # alone (NUMBER#24: no heading "24")
                return {"target": raw, "display": anchor.strip() or bdisp, "filename": bfn,
                        "anchor": self.section_of(bfn, anchor.strip()) if anchor.strip() else None}
        si = self.section_index.get(_art_norm(raw))
        if si:
            sfile, sslug, sart = si
            artwords = [w for w in _art_norm(sart).split() if len(w) >= 4]
            if any(w in ctx for w in artwords):
                return {"target": f"{sart}#{sslug}", "display": sart,
                        "filename": sfile, "anchor": sslug}
        return None

    def resolve_section(self, raw: str, ctx: set = None):
        """The whole section pass for a standalone caller: `§` form first, then the
        `#` / bare section-title forms.  (``resolve`` splits these around the fill —
        `§` before, the rest after — so a real article title wins over a same-named
        section; a section-only caller doesn't care about that straddle.)"""
        if "§" in raw:
            sr = self._resolve_sect(raw)
            if sr:
                return sr
        return self._section_post(raw, ctx or set())

    # -- 2. propose candidates (FILL) ---------------------------------------
    def candidates(self, name: str, *, superset: bool = False):
        """The tightest non-empty candidate bag from the fill ladder, with the rung
        that produced it: exact → alt → fold → subset → [superset] → first-word →
        fuzzy.  Pure recall (no picking, no gates).

        ``superset`` (title ⊂ link, reverse containment) is OFF by default: it wins
        on verbose work-title xrefs (UNITED STATES DECLARATION OF INDEPENDENCE ->
        the Declaration) but is poison for topics, where the contained title is a
        red herring (a given name / half a compound: Custard Apple -> APPLE).  The
        xref path turns it on; the topic path leaves it off."""
        bag = self.idx.exact(name)
        if bag:
            return bag, "exact"
        for alt in _topic_alternates(name):
            bag = self.idx.exact(alt)
            if bag:
                return bag, "alt"
        bag = self.idx.fold_match(name)
        if bag:
            return bag, "fold"
        bag = self.idx.subset(name)
        if bag:
            return bag, "subset"
        if superset:
            # `single_head_ok` is the xref path's opt-in: the topic path leaves
            # superset off entirely, so this cannot reach it.
            bag = self.idx.superset(name, single_head_ok=True)   # title ⊂ link
            if bag:
                return bag, "superset"
        bag = self.idx.firstword(name)
        if bag:
            return bag, "firstword"
        fn = self.idx.fuzzy(name)
        if fn:
            return [(fn, self.title_by_fn[fn])], "fuzzy"
        return [], "none"

    # -- 3. fish (pick one) --------------------------------------------------
    def fish(self, name, cands, *, path=None, prose=None, want_kind=None,
             trusted=True, qualifier=None):
        """Pick one candidate from a bag — the bucket path (topics), the reference
        prose (xrefs), or the source's own qualifier, as context.  Returns
        (fn, title, method), or (None, None, "abstain") for an untrusted cue whose
        prose clears no candidate."""
        return self.fisher.fish(name, cands, path or [], want_kind, prose=prose,
                                trusted=trusted, qualifier=qualifier)

    # -- editor-prose reference resolver (about page / Reader's Guide) -------
    def resolve_reference(self, name: str, *, prose: str = ""):
        """Resolve a display reference — an article mention in editor prose
        (about page, Reader's Guide) — to ``(filename, title)``, or ``None`` to
        leave it unlinked.  The ONE path both prose builders share: tight fill
        rungs (exact / alt / fold / subset) then the fisher with the surrounding
        paragraph as context.  A trailing ``.json`` name is a direct filename
        pin (an override target).  A single-word subset keeps comma-inverted
        semantics (FIELDING binds only FIELDING, …), so a bare caps word can't
        wander onto a compound title.  Abstain beats a wrong link."""
        if name.endswith(".json"):                     # a direct override pin
            title = self.title_by_fn.get(name)
            return (name, title) if title else None
        bag, tag = self.candidates(name)
        if not bag or tag not in ("exact", "alt", "fold", "subset"):
            return None
        if tag == "subset" and " " not in name.strip():
            # FOLDED on both sides, because the bag it filters was recalled with
            # accents folded.  Comparing raw strings here re-imposed a
            # sensitivity the rung had already dropped, and threw the candidate
            # away whenever the two sources disagreed about an accent — in
            # BOTH directions.  The Reader's Guide writes "Clémenceau" and the
            # article is titled CLEMENCEAU, GEORGES, so the guard rejected it;
            # equally a bare "Merimee" lost MÉRIMÉE.  This cannot widen recall:
            # it only filters what `subset` already returned, so a candidate the
            # fold rung did not produce still cannot appear here.
            nm = fold_accents(name.strip()).upper()
            bag = [c for c in bag
                   if fold_accents(c[1]).upper().startswith(nm + ",")
                   or fold_accents(c[1]).upper().startswith(nm + " ")]
            if not bag:
                return None
        if len(bag) == 1:
            return bag[0]
        # A name that IS one candidate's verbatim title picks it.
        exact_t = [c for c in bag if c[1].strip().upper() == name.strip().upper()]
        if len(exact_t) == 1:
            return exact_t[0]
        fn, title, _ = self.fish(name, bag, prose=prose)
        return (fn, title) if fn else None

    # -- article-xref orchestrator (Phase 5.4) -------------------------------
    def _topics_of(self, fn):
        if self._topic_map is None:
            self._topic_map = load_topic_map()
        return self._topic_map.get(fn)

    @staticmethod
    def _name_spans(name: str, cap: int = 12) -> list:
        """All contiguous word SPANS of a see-window, longest first.  A see
        target can sit at either end of its window ("the article on SHIPS" vs
        "UNIFORMS, NAVAL AND MILITARY …"), so unlike the (q.v.) suffix cuts
        the [see] ladder tries every span; the abstain-default gates keep the
        extra candidates cheap and safe."""
        ws = name.split()[:cap]
        spans = [" ".join(ws[i:j])
                 for n in range(len(ws), 0, -1)
                 for i in range(0, len(ws) - n + 1)
                 for j in (i + n,)]
        return spans or [name]

    def _see_pass(self, name: str, self_fn, src_cats):
        """One see-candidacy check for ONE name: substantial tight match +
        shared source topic.  -> filename | _SELF | None.

        A TIGHT MULTI-WORD match (exact/alt/fold on ≥2 content words — a full
        personal name folding onto its inverted title, JEAN FROISSART →
        FROISSART, JEAN) binds WITHOUT topic agreement: the name match itself
        is the guard the topic gate stood in for, and the coarse vol-29 topic
        map abstained 205 such near-certain binds (targets often simply
        uncategorized).  Everything looser keeps the topic gate — the
        single-word exacts (LIFE, SMITH, GIBBON) are where the junk lives."""
        bag, tag = self.candidates(name)       # superset off — component noise
        tight = tag in ("exact", "alt", "fold")
        n_content = len(content(wordset_f(name)))
        substantial = tight or (tag == "subset" and n_content >= 2)
        if not substantial:
            return None
        if tight and n_content >= 2:
            match = bag
        else:
            match = [c for c in bag
                     if (self._topics_of(c[0]) or set()) & src_cats]
            if not match and tight:
                # FISHER-COSINE BACKSTOP (single-word tight, topic-disjoint —
                # the GIBBON/CICERO class).  The kind-gate probe failed on
                # data (prose near a see-cue states no kind; nearest-noun
                # derivation is noise), but the source-lead vs candidate-lead
                # embedding separates cleanly: at τ=0.65 + 0.05 margin the
                # probe's ~60 binds were uniformly good (CICERO from seven
                # rhetoric articles, PLUTARCH, QUINTILIAN, EDDIUS) and the
                # junk class ("see Plate" = a figure plate; CODE, HALL) sits
                # ≤0.62.  Uniqueness posture kept: ONE candidate must clear
                # the bar AND the runner-up by the margin, else abstain.
                match = self._cosine_pick(bag, self_fn)
        if any(c[0] == self_fn for c in match):
            # `see ABIGAIL` inside ABIGAIL: the cue names THIS article — there
            # is nothing to point at, and a runner-up would bind a different
            # subject entirely.
            return _SELF
        if len(match) == 1:
            return match[0][0]
        if len(match) >= 2:
            fn, _, _ = self.fish(name, match,
                                 path=sorted(src_cats) if src_cats else None)
            if fn:
                return fn
        return None

    _SEE_COS_TAU = 0.65       # adjudicated 2026-07-24: junk class sits ≤0.62
    _SEE_COS_MARGIN = 0.05

    def _cosine_pick(self, bag, self_fn):
        """The see-tier cosine backstop: the ONE candidate whose lead embedding
        clears τ against the SOURCE article's lead, with the runner-up beaten
        by the margin.  Returns a 0- or 1-element candidate list (the caller's
        self-check then applies — a self-match cosines at 1.0 and must land in
        the match list so the terminal-self rule sees it)."""
        sv = self._emb.vector_of(self_fn) if self_fn else None
        if sv is None:
            return []
        scored = []
        for c in bag:
            cv = self._emb.vector_of(c[0])
            if cv is not None:
                scored.append((float(sv @ cv), c))
        if not scored:
            return []
        scored.sort(key=lambda s: -s[0])
        top, cand = scored[0]
        if top < self._SEE_COS_TAU:
            return []
        if len(scored) > 1 and top - scored[1][0] < self._SEE_COS_MARGIN:
            return []
        return [cand]

    def resolve_see(self, target: str, display: str = None, *,
                    self_fn: str = None, window: bool = False):
        """The UNTRUSTED tier (see / see also / cf): a real see points WITHIN
        the source article's own subject, so filter fill candidates to those
        sharing a source topic category and ABSTAIN when none do (bibliographic
        authors / verb-usage `see` land in other topics or none).  The shared
        category doubles as the fisher's bucket for any that qualify.  Only a
        SUBSTANTIAL tight match may bind — exact/alt/fold, or a subset covering
        ≥2 content words; a single-word surname/firstword match is a red
        herring (a wrong same-named person who may share the topic).

        ``window=True`` (a producer-stamped see-window, unasserted extent):
        every contiguous SPAN is tried; per candidate the minimal binding span,
        candidate picked by window coverage, tie toward fewest words — the
        same natural-extent pick as the (q.v.) suffix cuts.  A self-naming
        span stays TERMINAL here (unlike q.v.): the see-cue asserts one
        editorial pointer, not prose that happens to pass its own name.
        Returns ``(filename, cut)`` (both None when abstaining)."""
        # An uncategorized SOURCE no longer aborts outright: the tight
        # multi-word path binds without topics, and the topic-gated paths
        # simply find no agreeing candidate.
        src_cats = (self._topics_of(self_fn) if self_fn else None) or set()
        for name in (n for n in (target, display) if n):
            if not window:
                r = self._see_pass(name, self_fn, src_cats)
                if r is _SELF:
                    return None, None
                if r:
                    return r, name
                continue
            best: dict = {}      # fn -> (span_word_n, span)
            for span in self._name_spans(name):
                # A PARTIAL span must carry ≥2 content words: binding a
                # single word out of a longer window is the given-name junk
                # class (JAMES out of "Sir James Stephen").  The full window
                # may still bind on one word (the substantial gate inside
                # _see_pass governs it, as it always did).
                if span != name and len(content(wordset_f(span))) < 2:
                    continue
                r = self._see_pass(span, self_fn, src_cats)
                if r is _SELF:
                    return None, None
                if not r:
                    continue
                nw = len(span.split())
                cur = best.get(r)
                if cur is None or nw < cur[0]:
                    best[r] = (nw, span)
            if best:
                win_ws = content(wordset_f(name))

                def _spec(item):
                    fn_c, (nw, _span) = item
                    title_ws = content(wordset_f(
                        self.title_by_fn.get(fn_c, "")))
                    return (len(title_ws & win_ws), -nw)
                fn_b, (_, span_b) = max(best.items(), key=_spec)
                return fn_b, self._grow_cut(span_b, name, fn_b)
        return None, None

    # -- adjudicated overrides (first pass) ----------------------------------
    def adjudicated(self, target: str, *, self_fn: str = None, window: bool = False):
        """A hand-ruled resolution for this reference, consulted BEFORE any tier.

        Returns ``(filename, cut)`` — filename ``""`` to abstain outright — or
        ``None`` when there is no ruling.  Keyed on the normalized target's first
        path segment, so one ruling covers every citation of the same work — the
        rulings are about the WORK, not the individual citation.

        A stamped ``window`` is prose that ENDS in the reference, so its ruling is
        keyed on the reference's own words and met as a suffix, the longest first
        ("Finally, the victory gained by Geoffrey Martel" is ruled at GEOFFREY
        MARTEL); ``cut`` is those words, which are what the bake links.  Words
        that name different things in different articles (``only_here``: MILLET the
        painter in PAINTING, the grain elsewhere) are ruled for their ``source``
        alone, and that ruling is met before a general one.

        These are the irreducible cases: `Wealth of Nations` names no author in
        its link text, so NO resolver can reach SMITH, ADAM.  The caller still
        applies the self-reference rule afterwards (pointing Absalom and
        Achitophel at Dryden makes the citation INSIDE the Dryden article a
        self-link, which must still abstain)."""
        if self._adjudged is None:
            self._adjudged = {}
            # Undeclared: this book has no rulings.  Declared but unreadable
            # raises — it used to read as "no rulings", silently unlinking every
            # citation the user had adjudicated.
            from wikikit.corpora import current_corpus
            book = current_corpus()
            d = (json.loads(book.data("xref_adjudications.json").read_text(encoding="utf-8"))
                 if book.has_data("xref_adjudications.json") else {"entries": []})
            for e in d.get("entries", []):
                if e.get("by") != "user":
                    continue                      # model verdicts are FIXTURES
                key = e.get("key")
                if not key:
                    continue
                here = f"{e['source']}.json" if e.get("only_here") else None
                self._adjudged[here, key] = e.get("should") or ""
        # A window is prose: its slash is a formula's ("N<sub>2</sub>O"), no path.
        target = target or ""
        name = normalize_xref_target(target if window else target.split("/")[0])
        for cut in self._name_cuts(name) if window else [name]:
            for scope in ((self_fn, None) if self_fn else (None,)):
                fn = self._adjudged.get((scope, cut))
                if fn is not None:
                    return fn, cut
        return None

    # -- person tier ([[Author:…]] references) -------------------------------
    def _person_parts(self, raw: str):
        """(given tokens, SURNAME) for a personal name.  `Palmer, Roger` is
        already inverted (surname before the comma); `Charles de Rémusat` and
        `H. J. Mackinder` are given-first, so the surname is the last token.
        Particles ride with the surname, never with the givens."""
        def _givens(toks):
            # Initials are KEPT (they are the citation's whole given-name
            # content), but furniture must go: an `of`/`the` counted as a given
            # name "agrees" with any title carrying one — HENRY VIII OF ENGLAND
            # matched ENGLAND, THE CHURCH OF on the shared `OF`.
            return [t for t in toks
                    if t not in _PARTICLES and t not in _FURNITURE]

        raw = (raw or "").strip()
        if not raw:
            return [], None
        head, sep, tail = raw.partition(",")
        if sep and _TOK.findall(tail):                 # SURNAME, Given …
            toks = _TOK.findall(fold(head).upper())
            return _givens(_TOK.findall(fold(tail).upper())), (toks[-1] if toks else None)
        toks = [t for t in _TOK.findall(fold(raw).upper())]
        if not toks:
            return [], None
        return _givens(toks[:-1]), toks[-1]

    def resolve_person(self, target: str, display: str = None, *,
                       self_fn: str = None, prose: str = ""):
        """An `[[Author:…]]` reference → the EB biography of that person, or None.

        EB titles are SURNAME-FIRST (`RÉMUSAT, CHARLES FRANCOIS MARIE`) while a
        citation is given-first and often abbreviated (`Charles de Rémusat`,
        `H. J. Mackinder`).  So the SURNAME must be the candidate title's HEAD —
        matching on a given name identifies a DIFFERENT person, which is what
        produced JOHN VENN → McADAM, JOHN LOUDON — and at least one given name
        or initial must agree.  Most of these people have no EB article at all
        (MACKINDER, THORESEN, BARROWS: zero titles), so the default is abstain."""
        names = [n for n in (target, display) if n]
        # 1. Surname tier FIRST — it is the PRECISE one.  Rank candidates by how
        #    many givens agree and require a STRICT best: two equally supported
        #    candidates are two different people (ROUSSEAU, JEAN JACQUES vs
        #    ROUSSEAU DE LA ROTTIÈRE, JEAN SIMEON both answer to "Jean"), so
        #    abstain rather than guess.  It must precede the article rungs
        #    because an initials citation reduces to its surname alone, and
        #    `subset` then returns every article carrying that word ANYWHERE
        #    (W. M. Ramsay -> WILES, IRVNG RAMSAY).
        # Only the RICHEST form gets a vote on the surname tier.  Trying target
        # then display lets an abbreviation rescue a full name that correctly
        # declined: `James Craigie Robertson` abstains, then `J. C. Robertson`
        # binds ROBERTSON, JOSEPH on the `J`.  More spelled-out givens = more
        # evidence, so that form decides, and its abstention is final.
        def _richness(n):
            g, _s = self._person_parts(n)
            return (sum(1 for t in g if len(t) > 1), len(g))
        for raw in sorted(names, key=_richness, reverse=True)[:1]:
            givens, surname = self._person_parts(raw)
            if not surname or len(surname) < 2 or not givens:
                continue
            bag = [fn for fn in self.idx.word_fns.get(surname, ())
                   if fn != self_fn
                   and _TOK.findall(fold(self.title_by_fn[fn]).upper())[:1] == [surname]]
            if not bag:
                continue

            def _title_givens(fn):
                """The title's given names IN ORDER — everything after the
                surname head, minus honorifics/particles (`RAMSAY, SIR WILLIAM
                MITCHELL` -> [WILLIAM, MITCHELL])."""
                toks = _TOK.findall(fold(self.title_by_fn[fn]).upper())[1:]
                return [t for t in toks
                        if t not in _FURNITURE and t not in _PARTICLES]

            def _matches(g, t):
                return g == t or (len(g) == 1 and t.startswith(g))

            def _score(fn):
                t_giv = _title_givens(fn)
                # The FIRST given must agree.  A later one matching on its own is
                # a different person: `W. S. Crockett` binds SAMUEL on the `S`
                # while the `W` answers to nothing -> CROCKETT, SAMUEL RUTHERFORD.
                if not t_giv or not _matches(givens[0], t_giv[0]):
                    return 0
                rest = set(t_giv[1:])
                n = 2
                for g in givens[1:]:
                    if g in rest:
                        n += 2                          # a full given name
                    elif len(g) == 1 and any(w.startswith(g) for w in rest):
                        n += 1                          # an initial
                return n

            scored = sorted(((_score(fn), fn) for fn in bag), reverse=True)
            if scored and scored[0][0] > 0 and (
                    len(scored) == 1 or scored[0][0] > scored[1][0]):
                return scored[0][1]
        # 2. The TIGHT article rungs — an EB title often matches the citation
        #    outright, and covers what the surname tier cannot shape: mononyms
        #    (VOLTAIRE, MOSES) and `X of Y` regnal forms (HENRY VIII OF ENGLAND).
        # BOTH names here, unlike the surname tier.  Word-set matching is
        # ORDER-INDEPENDENT, which is how the old ladder got 1,390 of these right
        # ({PERCY,BYSSHE,SHELLEY} == {SHELLEY,PERCY,BYSSHE}) — and the short form
        # is often the one that matches: AULUS PERSIUS FLACCUS resolves through
        # its display `Persius`, JAN HUS through `John Huss`.  Restricting this
        # tier to the richest form threw those away.
        for raw in names:
            bag, tag = self.candidates(raw, superset=True)
            if tag not in _XREF_TIGHT:
                continue
            bag = [c for c in bag if c[0] != self_fn]
            if len(bag) == 1:
                return bag[0][0]
            # A lone surname may not be FISHED: {GARDNER} is contained in every
            # article mentioning a Gardner, and the fisher then picks one
            # (E. A. Gardner -> HEWETT, SIR PRESCOTT GARDNER).  An unambiguous
            # single hit is still fine — that is how VOLTAIRE binds.
            if len(bag) > 1 and len(content(wordset_f(raw))) >= 2:
                fn, _, _ = self.fish(raw, bag, prose=prose)
                if fn:
                    return fn
        # NOT attempted: person-kind containment (bind a title CONTAINED in the
        # reference when the candidate is person-kind), to recover the classical
        # /regnal short forms AULUS PERSIUS FLACCUS -> PERSIUS and WENCESLAUS II
        # OF BOHEMIA -> WENCESLAUS.  MEASURED: 63 binds, ~55 of them wrong —
        # knowing BOTH sides are people does not discriminate, because the
        # dangerous collision IS person-to-person: a modern author's GIVEN name
        # against the saint or monarch of that name (BERNARD BERENSON ->
        # BERNARD, SAINT; AGNES REPPLIER -> AGNES, SAINT).  What is missing is
        # not the kind but WHICH component identifies the person, and for these
        # name shapes the surname heuristic picks the wrong one (FLACCUS,
        # BOHEMIA).  That needs a name-shape model, not another gate.
        return None

    def _xref_pass(self, name, prose, self_fn, rungs):
        """One tier of the trusted ladder over one name: the folded-in target
        forms (Bible ref, colon-suffix), then the fill bag IF its rung is in
        this tier, fished on the reference's prose.  -> (fn, section) | None."""
        # A self-reference is only meaningful when it carries a SECTION anchor —
        # `ALGEBRAIC FORMS: SYMMETRIC FUNCTIONS` inside ALGEBRAIC FORMS is an
        # intra-article jump and must survive.  Without one it points the reader
        # at the page they are already on (SUPPLIANTS (AESCHYLUS) inside
        # AESCHYLUS), so it is a terminal abstain like any other self-match.
        b = self._try_bible(name)
        if b:
            return _SELF if b["filename"] == self_fn else (b["filename"], None)
        c = self._resolve_colon(name, self_fn=self_fn, whole_article=True)
        if c:
            if c["filename"] == self_fn and not c.get("anchor"):
                return _SELF
            return c["filename"], c.get("anchor")
        bag, tag = self.candidates(name, superset=True)
        if not bag or tag not in rungs:
            return None
        # `firstword` binds "any title CONTAINING the name's first word".  When
        # that first word is a RANK or a PARTICLE it identifies nobody, and the
        # rung reaches whichever title happens to carry the same packaging:
        # MARQUIS DE GROUCHY -> BEAUREGARD, MARQUIS DE, raised from the GROUCHY
        # article itself.  Eleven links in the corpus land that way, on four
        # destinations (BEAUREGARD 4, DELAMERE 3, LA PLACE 2, LA CONDAMINE),
        # one of them a BOOK — MONUMENTS DE LA PERSE, bound to a person.
        #
        # Scoped to this rung ON PURPOSE.  At `exact` the packaging word IS the
        # subject, and those bindings are right: of the 67 resolutions sharing
        # only such words with their target, 54 are exact matches on articles
        # about the titles themselves.  `resolve_see` already refuses the loose
        # case ("a single-word surname/firstword match is a red herring"); this
        # is the same judgement on the trusted side, where a self-evidently
        # empty key should not outrank abstaining.
        if tag == "firstword" and _head_is_packaging(name):
            return None
        if self_fn:
            # An article never links to ITSELF.  When self is the ONLY candidate
            # the reference NAMES this article (ANATOMY citing "Anatomy"), so the
            # whole ladder stops — descending would shop for an alternative and
            # bind something worse (ANATOMY -> ARTICLE).  Rendering falls back to
            # the display text, which is what a self-reference should read as.
            bag = [c for c in bag if c[0] != self_fn]
            if not bag:
                return _SELF
        qual = _qualifier_of(name)
        if len(bag) == 1:
            # A single candidate is normally the answer.  But an ALIAS can match
            # the whole parenthesised string exactly and still be the wrong
            # article — `Boston (Massachusetts)` hit Boston, Lincolnshire — and
            # this short-circuit returned it before the qualifier was consulted.
            # So widen to the bare-name bag and let the picker look.
            #
            # FAILS CLOSED: the widened answer is taken ONLY when the source's
            # own qualifier decided it.  An earlier version instead asked "does
            # this candidate satisfy the qualifier?" and widened on a NO — but
            # that test is lexical, so `Alexander I. (tsar)` (a lead reading
            # "emperor of Russia") read as a contradiction and rebound to a
            # Scottish king.  A failure to verify is not evidence of error.
            if qual:
                wide, _wt = self.candidates(
                    _QUALIFIER_RE.sub("", name).strip(), superset=True)
                if self_fn:
                    wide = [c for c in wide if c[0] != self_fn]
                if len(wide) > 1:
                    pick, _t, method = self.fish(
                        name, wide, prose=prose, qualifier=qual,
                        want_kind=lead_kind(qual))
                    if pick and method in ("qualifier", "qualifier-kind"):
                        return pick, None
            return bag[0][0], None
        # The source's own disambiguator, carried to the picker.  A qualifier
        # naming a KIND ("(town)", "(statesman)") is a want_kind; any other
        # ("(Egypt)", "(architecture)") is bucket context for the geo/field
        # rungs.  Both rungs already exist and are simply dark on this path —
        # xrefs never supplied them, so the fisher fell through to a cosine on
        # the reference's prose, which for `Down (hill)` in a Dunkirk footnote
        # points at county Down.  `lead_kind` IS the qualifier->kind mapping
        # (it searches _LEAD_NOUNS in whatever text it is given), so there is
        # no second vocabulary to keep in step.  (`qual` is read once, above.)
        fn, _, _ = self.fish(name, bag, prose=prose, qualifier=qual,
                             want_kind=lead_kind(qual) if qual else None)
        return (fn, None) if fn else None

    @staticmethod
    def _name_cuts(name: str) -> list:
        """Word-SUFFIX cuts of a reference name, longest first.  Extent
        selection is DISAMBIGUATION and lives here, in the resolver, not in a
        recognizer heuristic (fill dumb, fish smart): a producer stamps the
        total prose window before a ``(q.v.)`` ("celebrated in Latin alchemy
        as Geber") and which suffix IS the title is answered against the index
        — no title matches `ALCHEMY AS GEBER`; `GEBER` exists.  A tight
        wikilink target is its own longest cut, so cutting is a no-op on it.
        The title sits at the window's END, hence suffixes (the see-family's
        forward windows will cut prefixes on the [see] path when it lands)."""
        ws = name.split()
        return [" ".join(ws[i:]) for i in range(len(ws))] or [name]

    def resolve_xref(self, target: str, display: str = None, *,
                     prose: str = "", self_fn: str = None,
                     trusted: bool = True, embedded: bool = False,
                     window: bool = False, here: bool = False):
        """One inline article reference -> ``(filename, section, cut)`` (all
        None when nothing binds).  ``target`` is the extractor's normalized
        target OR a producer-stamped prose window; ``display`` the marker's
        display text when it differs; ``cut`` the exact name-cut that bound
        (== the full name for an ordinary link), so the bake can shorten a
        window-stamp's display to the words that ARE the reference.  TRUSTED
        cues always pick — the author declared the reference real, so a weak
        fish still beats no link; untrusted cues (see / cf) go through
        ``resolve_see`` and abstain by default.

        ``window=True`` marks an UNASSERTED extent (a producer-stamped prose
        window before ``(q.v.)``): the ladder then runs TIER-MAJOR over suffix
        cuts — every name and every cut at a tight tier before ANY at a loose
        one, so an exact match on a short cut beats a fuzzy match on a long
        one.  A wikilink's target is an ASSERTED extent — the author committed
        to those words — and is NEVER cut: measured over the 13,657 baseline
        link targets, uniform cutting changed 892 resolutions, heavily junk
        (SIXTUS IV cut to 'IV'; JESUS OF NAZARETH -> 'OF NAZARETH' ->
        NAZARETH; person citations cut to bare surnames past the first-given
        guards).  Extent-certainty is the one bit the «LN[w]» marker carries;
        it is NOT a policy kind — stamped windows resolve under the same
        trusted link policy as any «LN»."""
        if display and normalize_xref_target(display) == \
                normalize_xref_target(target):
            display = None
        if not trusted:
            # "see HISTORY, below": a see the text places in THIS article (``here``
            # — "below"/"above" right after it) and that names one of its own
            # headings points within the page, before any article.  PORTUGAL's
            # and TUNISIA's "(see History, below)" bound HISTORY, the article on
            # historiography.  Only with a heading: "see FLINT IMPLEMENTS, below"
            # is the article that follows (47 of 52 such sees, 2026-11-08).
            if here and self_fn:
                secs = self._article_sections(self_fn)
                for name in (n for n in (target, display) if n):
                    sec = match_section(secs, name, strict=True)
                    if sec and sec.get("slug"):
                        return self_fn, sec["slug"], name
            fn, cut = self.resolve_see(target, display, self_fn=self_fn,
                                       window=window)
            if fn:
                return fn, None, cut
            # Where no article binds, a see that names one of the referring
            # article's OWN headings ("see Part VIII", "see also Probable
            # Sources" in SHAKESPEARE) points within it — the same-article
            # `#section` form the colon path already yields.  Fallback only:
            # measured corpus-wide (2026-10-10), section-first re-pointed real
            # article references (see CAESAR in GERMANY, see OUDENARDE).
            if self_fn:
                secs = self._article_sections(self_fn)
                for name in (n for n in (target, display) if n):
                    sec = match_section(secs, name, strict=True)
                    if sec and sec.get("slug"):
                        return self_fn, sec["slug"], name
            return None, None, None
        names = [n for n in (target, display) if n]
        # A jump within the page (`#Regular Army`, normalized `: REGULAR ARMY`)
        # names a heading of THIS article; its display is prose, not a name.
        # Tried first for its four words, UNITED KINGDOM's "regular, or general
        # service, army" bound REGULAR over the article's own Regular Army
        # section (2026-11-06).  The target alone decides.
        base, colon, _ = normalize_xref_target(target).partition(": ")
        if colon and not base.strip():
            names = [target]
        elif not colon:
            # Prefer the MORE-SPECIFIC name first: the side carrying more content
            # words identifies the reference better (target `SAY` vs display
            # `Léon Say`).  Stable sort → target still leads on a tie.
            names.sort(key=lambda n: -len(content(wordset_f(n))))
        # An ADDRESS target (`Egypt#Mahommedan`) is as specific as a reference
        # gets — an article AND its heading — so it leads.  Sorted behind the
        # wordier display "Egypt: History (§ Mahommedan)", the display's colon
        # reading landed on the bare article first, at a heading EGYPT does not
        # print, and the address never ran (CALIPHATE, CARMATHIANS, 2026-11-07).
        loose = _XREF_LINK_LOOSE if embedded else _XREF_LOOSE
        for rungs in (_XREF_TIGHT, loose):
            for name in names:
                if not window:
                    r = self._xref_pass(name, prose, self_fn, rungs)
                    if r is _SELF:      # names THIS article — terminal abstain
                        return None, None, None
                    if r:
                        return r[0], r[1], name
                    continue
                # WINDOW cuts — evaluate every suffix cut at this tier, then
                # pick the candidate whose bound TITLE is most specific, at
                # its MINIMAL binding cut.
                #   * minimal cut per candidate: the subset rung binds a title
                #     at EVERY longer cut containing its words, so only the
                #     shortest binding cut is informative;
                #   * candidate choice: bound-TITLE content specificity first
                #     ("SEVEN YEARS' WAR" (3) beats "WAR" (1)); on a tie, the
                #     candidate whose minimal cut sits NEAREST THE CUE (fewest
                #     words) — the word beside (q.v.) is the reference, so
                #     PATRICIAN beats a title matched off the window's far end
                #     (the PERIOD/CAUCASUS/POTOMAC junk class).
                # A cut naming THIS article SKIPS (not terminal): a window
                # sweeps arbitrary prose, and an article mentioning its own
                # name mid-clause must not veto the real reference beside it
                # (SICILY's "but patrician (q.v.)").
                best: dict = {}      # fn -> (cut_word_n, cut, section)
                for cut in self._name_cuts(name):
                    r = self._xref_pass(cut, prose, self_fn, rungs)
                    if r is _SELF or not r:
                        continue
                    fn_c, sect_c = r
                    # The word BESIDE the cue is part of the reference.  Past
                    # the name rungs a title may bind that the cut merely
                    # contains: "nitric acid oxidizes it to parabanic acid
                    # (q.v.)" bound NITRIC ACID.
                    if (not self._holds_last_word(cut, fn_c)
                            and self._xref_pass(cut, prose, self_fn, _XREF_NAMED) != r):
                        continue
                    nw = len(cut.split())
                    cur = best.get(fn_c)
                    if cur is None or nw < cur[0]:     # minimal binding cut
                        best[fn_c] = (nw, cut, sect_c)
                if best:
                    win_ws = content(wordset_f(name))

                    def _spec(item):
                        fn_c, (nw, _cut, _s) = item
                        title_ws = content(wordset_f(
                            self.title_by_fn.get(fn_c, "")))
                        # COVERAGE, not raw title size: how much of the bound
                        # title the window actually contains.  MACDONNELL,
                        # SORLEY BOY covers 3 window words; ANTRIM, RANDAL
                        # MACDONNELL covers 1 — a big title matched on one
                        # word must not outrank the name spelled out in prose.
                        return (len(title_ws & win_ws), -nw)
                    fn_b, (_, cut_b, sect_b) = max(best.items(), key=_spec)
                    return fn_b, sect_b, self._grow_cut(cut_b, name, fn_b)
        return None, None, None

    def resolve_titled(self, target: str, *, prose: str = "", self_fn: str = None):
        """A link whose target does not look like a reference (`titled`, from the
        extractor): the article whose title it is, entire -> ``(filename, None)``,
        else ``(None, None)``."""
        if "/" in target or ":" in target:         # a page of some other work
            return None, None
        r = self._xref_pass(target, prose, self_fn, ("exact",))
        return (None, None) if r is _SELF or not r else (r[0], None)

    def _holds_last_word(self, cut: str, fn: str) -> bool:
        """Is the last word of a window cut, a plural or not, one of the bound
        title's?  ("hornfelses" is HORNFELS.)"""
        stem = lambda w: re.sub(r"(?:(?<=s)es|s+)$", "", fold_accents(w).lower()).rstrip("s")
        last = next((w for w in map(stem, reversed(re.findall(r"\w+", cut))) if w), "")
        return last in {stem(w) for w in re.findall(r"\w+", self.title_by_fn.get(fn, ""))}

    def _grow_cut(self, cut: str, name: str, fn: str) -> str:
        """Grow a minimal binding cut OUTWARD while each adjacent window word
        belongs to the bound title — display polish, resolution already made:
        "BOY MACDONNELL" grows to "SORLEY BOY MACDONNELL" (every added word is
        in MACDONNELL, SORLEY BOY); "OF ALCIBIADES" never grows ("of" carries
        no content).  The cut is a contiguous word-run of ``name``: a suffix
        for (q.v.) windows, any span for [see] windows."""
        title_ws = content(wordset_f(self.title_by_fn.get(fn, "")))
        words = name.split()
        cw = cut.split()
        start = next((k for k in range(len(words) - len(cw) + 1)
                      if words[k:k + len(cw)] == cw), None)
        if start is None:
            return cut
        i, j = start, start + len(cw)
        while i > 0:
            w = content(wordset_f(words[i - 1]))
            if not w or not w <= title_ws:
                break
            i -= 1
        while j < len(words):
            w = content(wordset_f(words[j]))
            if not w or not w <= title_ws:
                break
            j += 1
        return " ".join(words[i:j])

    # -- orchestrator --------------------------------------------------------
    def resolve(self, raw_name: str, want=(), ctx: set = None, path=None,
                prose=None):
        """NAME -> article dict (or an unresolved dict).  Stages: (1) `§` sections,
        (2) exact word-set FILL, (3) FISH a collision by context — the bucket
        (topics) or the reference ``prose`` (xrefs) — / kind / embedding, (4)
        LOOSEN empty bags (recall, then fish), gated so a typed bucket never binds
        a wrong-kind article; (5) post-fill section forms."""
        want_kind = want[0] if want else None
        path = path or []
        ctx = ctx or set()

        def _kind_ok(fn):
            # Reject only where reliable: ethnic/nature never bind a place; a
            # peerage topic must land on a biographical title.  Inert for xrefs
            # (want_kind None → True).
            if not want_kind or want_kind in _WANT_PLACE:
                return True
            if want_kind in ("ethnic", "nature"):
                return lead_kind(self._opening(fn)) not in _PICK_PLACE
            if _PEERAGE.search(raw_name):
                t = self.title_by_fn.get(fn, "")
                return ("," in t) or bool(_PEERAGE.search(t))
            return True

        def _fish_gated(cands, tag):
            fn, _, m = self.fish(raw_name, cands, path=path, prose=prose,
                                 want_kind=want_kind)
            return self._res(fn, tag + ":" + m) if (fn and _kind_ok(fn)) else None

        # 1. sections (`§` — before fill, so an explicit section ref wins)
        if "§" in raw_name:
            sr = self._resolve_sect(raw_name)
            if sr:
                return sr
        # 2. fill — exact word-set
        hits = self.idx.exact(raw_name)
        # 2a. feature-kind broadening (a Rivers/Lakes bucket wants ZUG, LAKE OF).
        if want_kind in _BROADEN_KINDS and not (
                len(hits) == 1 and kind_qualifies(
                    lead_kind(self._opening(hits[0][0])), want_kind)):
            pick = pick_by_kind(self.idx.subset(raw_name), want_kind, self._opening)
            if pick is not None:
                return self._res(pick, "broaden")
        if len(hits) == 1:
            return self._res(hits[0][0], "unique")
        if len(hits) >= 2:                                    # collision -> fish
            fn, _, m = self.fish(raw_name, hits, path=path, prose=prose,
                                 want_kind=want_kind)
            if fn:
                return self._res(fn, "fish:" + m)
        # 3b. folded-in xref target forms — reached only on an empty exact bag;
        #     inert for topics (no BIBLE/ shapes, no resolving colon-suffixes).
        b = self._try_bible(raw_name)
        if b:
            return b
        c = self._resolve_colon(raw_name)
        if c:
            return c
        # 4. loosen empty bags (recall only, tightest first, then fish; kind-gated)
        for alt in _topic_alternates(raw_name):               # name-side or/paren alts
            h = self.idx.exact(alt)
            if len(h) == 1 and _kind_ok(h[0][0]):
                return self._res(h[0][0], "loosen:alt")
            if len(h) >= 2:
                r = _fish_gated(h, "loosen:alt-fish")
                if r:
                    return r
        h = self.idx.fold_match(raw_name)                     # diacritic fold
        if len(h) == 1 and _kind_ok(h[0][0]):
            return self._res(h[0][0], "loosen:fold")
        if len(h) >= 2:
            r = _fish_gated(h, "loosen:fold-fish")
            if r:
                return r
        h = self.idx.subset(raw_name)                         # subset (name ⊂ title; content)
        if h:
            r = _fish_gated(h, "loosen:subset")
            if r:
                return r
        h = self.idx.firstword(raw_name)                      # any title w/ first word
        if len(h) == 1 and _kind_ok(h[0][0]):
            return self._res(h[0][0], "loosen:firstword")
        if len(h) >= 2:
            r = _fish_gated(h, "loosen:firstword-fish")
            if r:
                return r
        # The TOC path opts INTO the OCR edit-distance pass: recall beats
        # precision for topics, and the kind gate below catches the wild hits.
        fn = self.idx.fuzzy(raw_name, aggressive=True)
        if fn and _kind_ok(fn):
            return self._res(fn, "loosen:fuzzy")
        # 5. post-fill section forms (`#anchor`, or the name IS a section title)
        post = self._section_post(raw_name, ctx)
        if post:
            return post
        return {"target": raw_name, "display": raw_name}


def build_resolver():
    """Back-compat factory: the classified-TOC caller expects a callable
    ``resolve(name, want, ctx, path)``.  Returns the bound method."""
    return LinkResolver().resolve
