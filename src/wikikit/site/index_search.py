#!/usr/bin/env python3
"""Load a book's articles into Meilisearch, under the book's own index.

    MEILI_MASTER_KEY=… MEILI_INDEX=anthon ARTICLES_DIR=data/derived/articles \
      python index_search.py

Stdlib only, and run as a plain file: a deploy ships it to the search host with
markers.py beside it.  The index is deleted and made again, so its name has no
default — one Meilisearch serves several books.
"""
import json
import os
import re
import glob
import html
import sys
import urllib.request

# markers.py is pure-stdlib and is shipped to ~ next to this script by the
# rebuild deploy step, so search indexing uses the SAME marker->text converter
# as the export (wikikit.markers) -- no separate EC2 copy of the strip logic.
# Locally (running from the repo) there is no shipped copy, so fall back to the
# installed engine.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from markers import markers_to_text
except ModuleNotFoundError:
    from wikikit.markers import markers_to_text

# The key has NO default.  One used to sit here, and it was the production
# master key, published in this public repository (rotated 2026-09-29).  On
# EC2 the deploy passes it from ~/.meili_master_key; nothing else carries it.
MEILI_URL = os.environ.get("MEILI_URL", "http://localhost:7700")
MEILI_KEY = os.environ.get("MEILI_MASTER_KEY")
if not MEILI_KEY:
    sys.exit("MEILI_MASTER_KEY is not set — on EC2 it is in ~/.meili_master_key")
INDEX_NAME = os.environ.get("MEILI_INDEX")
if not INDEX_NAME:
    sys.exit("MEILI_INDEX is not set — the book's search index (Corpus.search_index)")
ARTICLES_DIR = os.environ.get("ARTICLES_DIR", os.path.expanduser("~/articles"))
BATCH_SIZE = 500

HEADERS = {
    "Content-Type": "application/json",
    "Authorization": f"Bearer {MEILI_KEY}",
}


def meili_request(method, path, data=None):
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(
        f"{MEILI_URL}{path}",
        data=body,
        headers=HEADERS,
        method=method,
    )
    try:
        resp = urllib.request.urlopen(req, timeout=60)
        return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def plain_spellings(text):
    """The words written with a ligature, spelled out ("Aeneas" for Æneas),
    each once: the engine folds accents, not æ and œ, and few readers type
    them.  Searched, never shown."""
    words = {w for w in re.findall(r"\w+", text) if re.search("[ÆæŒœ]", w)}
    for ligature, letters in (("Æ", "Ae"), ("æ", "ae"), ("Œ", "Oe"), ("œ", "oe")):
        words = {w.replace(ligature, letters) for w in words}
    return " ".join(sorted(words))


_NOTE = re.compile(r'<li id="fn-(\d+)"[^>]*>\s*<a\b[^>]*>[^<]*</a>')
_BLOCK_TAG = re.compile(r"</?(?:p|div|br|li|ul|ol|table|tr|td|th)\b[^>]*>", re.I)


def notes_of(article):
    """The article's footnotes as text, in order: the first is the page's note
    1.  Read from the page itself, whose numbers they must keep: a result
    leads to #fn-N."""
    _, _, listed = article.get("rendered_html", "").partition('<div class="footnotes">')
    parts = _NOTE.split(listed.partition("</ol></div>")[0])
    numbers = [int(n) for n in parts[1::2]]
    if numbers != list(range(1, len(numbers) + 1)):
        sys.exit(f"{article['id']}: its notes are not numbered 1, 2, 3 …: {numbers[:12]}")
    return [" ".join(html.unescape(re.sub(r"</?\w[^>]*>", "", _BLOCK_TAG.sub(" ", p))).split())
            for p in parts[2::2]]


def add_documents(batch):
    """Send one batch; a refused one stops the run, so a short index is never
    reported as a whole one."""
    status, answer = meili_request("POST", f"/indexes/{INDEX_NAME}/documents", batch)
    if not 200 <= status < 300:
        sys.exit(f"the search engine refused {len(batch)} articles: HTTP {status} {answer[:300]!r}")


def list_article_files():
    """List all article .json files in the local articles directory."""
    files = sorted(glob.glob(os.path.join(ARTICLES_DIR, "*.json")))
    return [f for f in files
            if "index.json" not in f
            and "contributors.json" not in f
            and "front_matter" not in f
            and "volumes.json" not in f]


def main():
    # Delete and recreate index
    print("Recreating index...")
    meili_request("DELETE", f"/indexes/{INDEX_NAME}")
    meili_request("POST", "/indexes",
                  {"uid": INDEX_NAME, "primaryKey": "id"})
    meili_request("PATCH", f"/indexes/{INDEX_NAME}/settings", {
        "searchableAttributes": ["title", "title_plain", "known_as.name", "body", "contributors", "notes", "plain"],
        "displayedAttributes": [
            "id", "title", "article_type", "volume", "page_start",
            "page_end", "body", "body_start", "body_length", "filename",
            "contributors", "known_as", "notes",
        ],
        "filterableAttributes": [
            "volume", "article_type", "body_length", "page_start",
            "page_end", "contributors",
        ],
        "sortableAttributes": ["title", "volume", "page_start"],
    })

    # List all article files
    print("Listing article files...")
    files = list_article_files()
    print(f"Found {len(files)} article files")

    batch = []
    total = 0

    for i, filepath in enumerate(files):
        try:
            with open(filepath, encoding="utf-8") as fh:
                article = json.load(fh)
        except Exception as e:
            print(f"  Skip {filepath}: {e}", file=sys.stderr)
            continue

        if "id" not in article or "volume" not in article:
            continue

        # ONE marker->text converter (wikikit.markers.markers_to_text,
        # shipped here as markers.py): strips the TITLE head (indexed directly
        # as the `title` field), drops non-prose block markers, keeps inline
        # prose, and collapses links to their display text.
        body = " ".join(markers_to_text(article.get("body", "")).split())
        notes = notes_of(article)
        words = body.split()
        body_start = (" ".join(words[:10]) + "\u2026"
                       if len(words) > 10 else " ".join(words))

        doc = {
            "id": article["id"],
            "title": article["title"],
            "title_plain": plain_spellings(article["title"]),
            "known_as": article.get("known_as", []),
            "plain": plain_spellings(" ".join([body, *notes])),
            "notes": notes,
            "article_type": article.get("article_type", "article"),
            "volume": article["volume"],
            "page_start": article["page_start"],
            "page_end": article["page_end"],
            "body": body,
            "body_start": body_start,
            "body_length": len(words),
            "filename": os.path.basename(filepath),
            "contributors": ", ".join(
                c["full_name"] for c in article.get("contributors", [])
            ),
        }
        batch.append(doc)

        if len(batch) >= BATCH_SIZE:
            add_documents(batch)
            total += len(batch)
            print(f"Indexed {total} articles...")
            sys.stdout.flush()
            batch = []

    if batch:
        add_documents(batch)
        total += len(batch)

    print(f"Done. Indexed {total} articles.")


if __name__ == "__main__":
    main()
