"""Single source of truth for transcription-typo corrections.

`data/corrections.json` contains per-volume literal `{from, to}` text
replacements applied to source-page wikitext before downstream pipeline
stages see it.  Three stages need these corrections applied:

* `prepare_wikitext` — corrects `page.wikitext` consumed by
  detect_boundaries, transform_articles, etc.
* `extract_contributors` — reads `raw_text` from JSON files directly
  (bypassing the SourcePage.wikitext path) when scanning footer
  initials, so it must re-apply corrections to its input.
* `build_contributor_table` (Tools) — same shape as
  extract_contributors; reads raw JSON and needs corrections.

Without a shared utility each stage either duplicates the logic (the
prior state — three byte-identical copies of `_apply_corrections`)
or silently no-ops corrections on its path.

Format of `data/corrections.json`:

  {
    "1:493": [{"from": "...", "to": "..."}, ...],
    "6:680": [...]
  }

Keys are `"{volume}:{page}"` strings.  Lookup is by volume prefix; the
page number is informational (helps a human locate the source typo)
and doesn't affect application order.

NOTES.  `data/notes.json` holds what the book's own editors published about
its text later (the DNB's Errata of 1904), as footnotes: the text stays as
printed.  Same keys; each entry is the place and the note,

    {"before": "elected master in 1614.", "after": " He", "note": "Errata, 1904: ..."}

and is set as `<ref>note</ref>` between the two, once the corrections are in.
"""

from __future__ import annotations

import json

_cache: dict | None = None
_notes: dict | None = None


def load_corrections() -> dict:
    """The book's `corrections.json`, loaded once.

    A book that does not DECLARE corrections has none — the DNB, for one,
    which previously shared this path and would have been handed EB1911's.  A
    book that declares them and has lost the file fails: this used to return
    `{}` for an absent file, which made "corrections silently not applied" look
    exactly like "no corrections needed"."""
    global _cache
    if _cache is not None:
        return _cache
    from wikikit.corpora import current_corpus
    book = current_corpus()
    if not book.has_data("corrections.json"):
        _cache = {}
        return _cache
    with book.data("corrections.json").open(encoding="utf-8") as f:
        _cache = json.load(f)
    return _cache


def load_notes() -> dict:
    """The book's `notes.json`, loaded once; {} for a book that declares none."""
    global _notes
    if _notes is None:
        from wikikit.corpora import current_corpus
        book = current_corpus()
        _notes = json.loads(book.data("notes.json").read_text(encoding="utf-8")) if book.has_data("notes.json") else {}
    return _notes


def _set_notes(text: str, vol_prefix: str) -> str:
    """Each note at its place: once set, its two sides no longer meet, so
    setting twice is a no-op."""
    for key, entries in load_notes().items():
        if key.startswith(vol_prefix):
            for n in entries:
                text = text.replace(n["before"] + n["after"], f"{n['before']}<ref>{n['note']}</ref>{n['after']}")
    return text


def apply_corrections(text: str, volume: int) -> str:
    """Apply every `corrections.json` entry whose key begins with
    `"{volume}:"` to `text`, then set the volume's notes.  Each entry is a
    literal `str.replace`, so applying twice is a no-op."""
    corrs = load_corrections()
    vol_prefix = f"{volume}:"
    for key, entries in corrs.items():
        if not key.startswith(vol_prefix):
            continue
        if not isinstance(entries, list):
            continue
        for c in entries:
            if isinstance(c, dict) and "from" in c and "to" in c:
                text = text.replace(c["from"], c["to"])
    return _set_notes(text, vol_prefix)


def reset_cache() -> None:
    """Test-only: clear the caches so a changed corrections or notes file is
    re-read within a single process."""
    global _cache, _notes
    _cache = _notes = None
