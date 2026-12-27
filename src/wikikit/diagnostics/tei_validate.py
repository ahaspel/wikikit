"""Does every article's TEI validate against the OFFICIAL TEI P5 schema?

    uv run --with lxml python -m wikikit.diagnostics.tei_validate            # whole corpus
    uv run --with lxml python -m wikikit.diagnostics.tei_validate --sample 500
    uv run --with lxml python -m wikikit.diagnostics.tei_validate --article AFRICA

THE SCHEMA IS EXTERNAL ON PURPOSE.  A RELAX NG hand-written from our own output
would only restate what `export/tei.py` already does — a tautology, and the
`current output is not an oracle` trap.  `tei_all.rng` (beside this module) is the TEI
Consortium's own schema, vendored (1.0 MB) so the gate never depends on
tei-c.org being reachable during a build.

WHAT IT CATCHES THAT A LEAK SCAN CANNOT.  Validation is a genuinely independent
net: a `<cell>` outside a `<row>`, an unclosed `<hi>`, a `<p>` inside an inline
element, a `<formula>` with element content, an empty `<editorialDecl/>`, a
duplicate `@xml:id`.  Every one of those was a real defect in the first writer,
and none of them leaves a marker behind for a leak scan to find.  It found seven
distinct classes on the day it was first run.

AND WHAT THE SCHEMA CANNOT CATCH: it takes any string for an address and any text
for a link's.  Seven deposits printed each link's address beside its text
("Marduk|Marduk") and pointed it at an id no document had, all of them valid.  So
the links are read back too: each ref names an entry or section that exists, and
prints what the article's own link prints.  Raw codes, lost notes and lost tables
are counted for the same reason: some 200 articles' printed their codes as text.

lxml is fetched on demand (`--with lxml`) rather than added as a project
dependency — the same pattern `deploy.sh` uses for `huggingface_hub`.
"""
from __future__ import annotations

from wikikit.corpora import current_corpus
from wikikit.export.corpus import load_corpus
from wikikit.markers import baked_link_texts, note_and_table_counts, raw_codes
import argparse
import collections
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
from wikikit.corpora import book_root

ROOT = book_root()                     # the BOOK's repository: its articles

# The vendored TEI schema is the ENGINE's file, shipped beside this module.
SCHEMA = Path(__file__).resolve().parent / "tei_all.rng"
ARTICLES = ROOT / current_corpus().derived("articles")


def _unspaced(s: str) -> str:
    return "".join(s.split())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=0,
                    help="validate a random N instead of the whole corpus")
    ap.add_argument("--article", help="validate one article by title")
    ap.add_argument("--seed", type=int, default=5)
    args = ap.parse_args()

    try:
        from lxml import etree
    except ImportError:
        print("  lxml is required: uv run --with lxml python "
              "-m wikikit.diagnostics.tei_validate", file=sys.stderr)
        return 2
    if not SCHEMA.is_file():
        print(f"  missing schema: {SCHEMA}", file=sys.stderr)
        return 2

    from wikikit.export.tei import article_to_tei, document_name

    rng = etree.RelaxNG(etree.parse(str(SCHEMA)))
    # Through the ONE reader.  This read `except Exception: continue`, so an
    # article the gate could not read was skipped and the gate still reported
    # clean — invisible until wikikit step 3, because the path was spelled in
    # pieces the corpus-read ratchet could not see.  load_corpus RAISES on an
    # unreadable payload: a gate that cannot read an article must stop.
    payloads, _ = load_corpus(ARTICLES)
    items = sorted(payloads.items())            # the same files, same order
    if args.sample:
        import random
        random.seed(args.seed)
        items = random.sample(items, min(args.sample, len(items)))

    ok = invalid = malformed = 0
    errs: collections.Counter = collections.Counter()
    offenders: list = []
    ids: dict[str, set[str]] = {}                # document → its xml:ids
    refs: list[tuple[str, str]] = []             # (document, internal target)
    unlike: list[tuple[str, str, str]] = []      # (title, the link's text, the ref's)
    raw: list[tuple[str, str]] = []              # (title, a code printed as text)
    short: list[tuple[str, str, int, int]] = []  # (title, notes or tables, had, has)
    t0 = time.time()
    for _path, d in items:
        if not d.get("body"):
            continue
        if args.article and (d.get("title") or "") != args.article:
            continue
        xml = article_to_tei(d)
        try:
            doc = etree.fromstring(xml.encode("utf-8"))
        except etree.XMLSyntaxError as e:
            malformed += 1
            errs[f"NOT WELL-FORMED: {str(e)[:60]}"] += 1
            if len(offenders) < 20:
                offenders.append((d.get("title"), str(e)[:80]))
            continue
        name = document_name(d.get("stable_id"))
        ids[name] = set(doc.xpath("//@xml:id"))
        found = [r for r in doc.iter("{*}ref") if ".xml#" in (r.get("target") or "")]
        refs += [(name, r.get("target")) for r in found]
        printed = [_unspaced("".join(r.xpath(".//text()[not(ancestor::*[local-name()='note'][ancestor::*[local-name()='ref']])]"))) for r in found]
        ours = [_unspaced(t) for t in baked_link_texts(d["body"])]
        if printed != ours:
            i = next((i for i, (a, b) in enumerate(zip(ours, printed)) if a != b), min(len(ours), len(printed)))
            unlike.append((d.get("title") or "", (ours + ["(none)"])[i] if i <= len(ours) else "", (printed + ["(none)"])[i]))
        notes, tables = note_and_table_counts(d["body"])
        raw += [(d.get("title") or "", m) for m in raw_codes(xml)]
        short += [(d.get("title") or "", what, had, has) for what, had, has in (
            ("notes", notes, len(doc.findall(".//{*}note[@place='foot']"))),
            ("tables", tables, len(doc.findall(".//{*}table")))) if had != has]
        if rng.validate(doc):
            ok += 1
        else:
            invalid += 1
            first = list(rng.error_log)[0]
            errs[first.message[:70]] += 1
            if len(offenders) < 20:
                offenders.append((d.get("title"), first.message[:80]))

    n = ok + invalid + malformed
    print(f"  TEI validation — {n:,} article(s) in {time.time() - t0:.0f}s")
    print(f"    valid           : {ok:,}")
    print(f"    INVALID         : {invalid:,}")
    print(f"    not well-formed : {malformed:,}")
    if errs:
        print("\n  by first error:")
        for m, c in errs.most_common(12):
            print(f"     {c:>6}  {m}")
        print("\n  offenders:")
        for t, m in offenders:
            print(f"     {str(t)[:30]:<32} {m}")
        return 1
    print("\n  OK: every article validates against TEI P5.")

    # A sample holds only some of the documents, so only its own can be looked in.
    dead = [(f, t) for f, t in refs
            if (t.split("#")[0] in ids or not (args.sample or args.article))
            and t.split("#")[1] not in ids.get(t.split("#")[0], ())]
    print(f"    links           : {len(refs):,}")
    print(f"    to nothing      : {len(dead):,}")
    print(f"    misprinted      : {len(unlike):,} article(s)")
    print(f"    raw codes       : {len(raw):,}")
    print(f"    notes or tables lost: {len(short):,} article(s)")
    for row in [*dead[:12], *unlike[:12], *raw[:12], *short[:12]]:
        print("     ", *(str(x)[:60] for x in row), sep=" | ")
    return 1 if dead or unlike or raw or short else 0


if __name__ == "__main__":
    sys.exit(main())
