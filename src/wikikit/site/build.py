"""The site's served files: `page(name)` makes one, `assemble_site()` all.

    uv run python -m wikikit.site.build          # writes <derived>/site/

A served name is either an ENGINE page (`pages/`, its `@@name@@` tokens filled
from the book's profile; a binary file there, a font, copied verbatim) or a
file in the book's `site_dir`, copied verbatim but for the library's imprint.
The two sets may not overlap: a book page shadowing an engine page would be a
fork of the viewer, not a customisation of it.
"""
from __future__ import annotations

import html
import json
import re
import sys
from html.entities import codepoint2name
from pathlib import Path

from wikikit.corpora import book_root, current_corpus

PAGES = Path(__file__).resolve().parent / "pages"

#: The book's names a page may ask for — the only tokens `fill` accepts.
FIELDS = frozenset({"work_name", "edition_label", "monogram", "search_key",
                    "search_index", "analytics_code", "volume_scans_url",
                    "contributor_example", "root", "text_face", "masthead",
                    "topics_scans", "topics_note"})

#: What the engine's pages link to that only the book can supply.
BOOK_PAGES = frozenset({"home.html", "ancillary.html", "favicon.svg"})

#: The kinds of file a book's site folder serves; its builders stay behind.
SERVED = frozenset({".html", ".js", ".css", ".svg", ".jpg", ".png", ".woff2"})

#: A book's own text face (`Corpus.text_face`): its @font-face rules.
FACE = "face.css"

#: The engine pages whose `@@name@@` tokens are filled; any other engine file
#: (the Greek face's fonts and their licence) is served as it is.
FILLED = frozenset({".html", ".js"})

#: The engine pages only a book with a topic index serves.
TOPIC_PAGES = frozenset({"topics.html", "life-dates.js"})

#: The library every book belongs to: a book's own page says `<!-- imprint -->`
#: where the line is to stand (its home page and its About page).
IMPRINT_MARK = "<!-- imprint -->"
IMPRINT = ('<p class="imprint" style="margin: 14px 0; text-align: center; text-indent: 0; '
           'font-size: 0.82rem; color: var(--muted);">'
           'A <a href="https://referenceroom.org/" style="color: var(--link);">Reference Room</a> edition</p>')

#: The one served file neither side writes by hand — `wikikit.site.stamp`
#: generates it from the corpus, into the assembled folder.
STAMP = "build-stamp.js"

#: What `--page` exits with for a file the site does not have.
NO_PAGE = 3

# `@@name@@` in HTML text or an attribute; `@@name|js@@` inside a JS string;
# `@@name|css@@` in a style sheet, as it stands.
_TOKEN = re.compile(r"@@([a-z_]+)(\|js|\|css)?@@")


# `@@if name@@ … @@end@@`: kept only for a book that has the thing named.
_IF = re.compile(r"@@if ([a-z_]+)@@(.*?)@@end@@", re.S)


def _book_has(name: str) -> bool:
    """What the engine's pages may ask of a book, so that they offer a reader
    only what it has: volumes to choose among, contributors, topics, downloads, plates;
    and whether its text face is its own or the engine's (Georgia, Greek in Didot)."""
    corpus = current_corpus()
    if name in ("downloads", "own_face", "engine_face"):
        folder = book_root() / corpus.need("site_dir")
        if name == "downloads":
            return (folder / "download.html").is_file()
        return (folder / FACE).is_file() == (name == "own_face")
    return {"volumes": len(corpus.pages) != 1, "one_alphabet": corpus.one_alphabet, "one_order": not corpus.one_alphabet,
            "letters": len(corpus.pages) == 1 or corpus.one_alphabet,
            "contributors": corpus.bind_contributors is not None,
            "plates": corpus.is_plate is not None,
            "topics": corpus.topics, "topics_scans": bool(corpus.topics_scans), "topics_note": bool(corpus.topics_note),
            "life_dates": corpus.articles_are_people, "other_topics": not corpus.articles_are_people,
            "no_scans": not (book_root() / corpus.derived("scans")).is_dir(),
            "analytics": bool(corpus.analytics_code)}[name]


def out_dir() -> Path:
    """Where the assembled site goes — what deploy uploads."""
    return book_root() / current_corpus().derived("site")


def _html(value: str) -> str:
    # The pages spell non-ASCII as named entities (`&aelig;`), and a filled
    # value follows suit, so a page's bytes never depend on its charset.
    text = html.escape(value)
    return "".join(ch if ord(ch) < 128
                   else f"&{codepoint2name[ord(ch)]};" if ord(ch) in codepoint2name
                   else f"&#{ord(ch)};" for ch in text)


def _js(value: str) -> str:
    # The body of a double-quoted JS string, safe inside an inline <script>.
    return json.dumps(value)[1:-1].replace("</", "<\\/")


def monogram_mark(letters: str) -> str:
    """The letters inside the header's 32-unit badge.  Three do not fit across
    it, so they go down it on the diagonal, bold (the DNB; user, 2026-12-28)."""
    if len(letters) == 3:
        return "".join(
            f'<text x="{x}" y="{y}" text-anchor="middle" font-family="Georgia, serif" font-size="10.5" '
            f'font-weight="bold" fill="currentColor">{_html(c)}</text>'
            for c, x, y in zip(letters, (9.5, 16, 22.7), (12.6, 19.7, 26.8)))
    return ('<text x="16" y="22" text-anchor="middle" font-family="Georgia, serif" font-size="16" '
            f'fill="currentColor" style="letter-spacing:-0.3px">{_html(letters)}</text>')


def masthead() -> str:
    """The badge and the book's name, linked home: the head of every page, the
    engine's and the book's own, with the page's name under it (user, 2026-12-28)."""
    corpus = current_corpus()
    return (
        '<h1 style="margin: 0; font-variant: normal; letter-spacing: 0.02em; font-size: 1.3rem; font-style: italic; color: #5c4a32;">'
        f'<a href="{_html(corpus.need("root"))}/home.html" style="color: inherit; text-decoration: none; font-style: normal;">'
        '<svg viewBox="0 0 32 32" width="32" height="32" style="vertical-align: middle; margin-right: 10px;" aria-hidden="true">'
        '<rect x="1" y="1" width="30" height="30" fill="none" stroke="currentColor" stroke-width="1"/>'
        '<rect x="3.5" y="3.5" width="25" height="25" fill="none" stroke="currentColor" stroke-width="0.6"/>'
        f'{monogram_mark(corpus.need("monogram"))}</svg>'
        f'<span style="font-style: italic;">{_html(corpus.need("work_name"))}, {_html(corpus.need("edition_label"))}</span></a></h1>')


def page_head(name: str, links: list[tuple[str, str]]) -> str:
    """The head of a page the book writes itself: `masthead`, its links, and
    the page's own name (HTML) beneath."""
    row = "\n        &nbsp;&middot;&nbsp;\n".join(f'        <a href="{to}">{words}</a>' for words, to in links)
    return (
        '<div style="display: flex; flex-wrap: wrap; gap: 6px 20px; align-items: center; justify-content: space-between; margin-bottom: 12px;">\n'
        f'      {masthead()}\n      <div style="font-size: 0.9rem;">\n{row}\n      </div>\n    </div>\n    '
        f'{PAGE_NAME.format(name)}')


#: As the engine's index and contributors pages print it.
PAGE_NAME = ('<h2 style="margin: 0 0 14px; font-size: 1.25rem; font-weight: normal; font-variant: small-caps; '
             'letter-spacing: 0.06em; color: #5c4a32;">{}</h2>')


def fill(text: str, source: str) -> str:
    """One engine page with the book's names in place of its tokens.

    Strict both ways: a token naming no site field, a field the book lacks
    (`Corpus.need`), or a stray `@@` raises — never a hole in a served page."""
    corpus = current_corpus()

    def one(m: re.Match) -> str:
        name, form = m.groups()
        if name not in FIELDS:
            raise KeyError(f"{source}: @@{name}@@ is not a site field")
        if name == "masthead":
            return masthead()
        value = corpus.need(name)
        if form == "|css":
            return value
        return _js(value) if form else _html(value)

    text = _IF.sub(lambda m: m.group(2) if _book_has(m.group(1)) else "", text)
    if "@@" in _TOKEN.sub("", text):
        raise ValueError(f"{source}: a malformed @@…@@ token")
    return _TOKEN.sub(one, text)


def _sources() -> dict[str, Path]:
    engine = {p.name: p for p in PAGES.iterdir()
              if p.is_file() and (current_corpus().topics or p.name not in TOPIC_PAGES)}
    folder = book_root() / current_corpus().need("site_dir")
    book = {p.name: p for p in folder.iterdir()
            if p.is_file() and p.suffix in SERVED}
    clash = sorted(engine.keys() & book.keys())
    if clash:
        raise ValueError(f"{folder} shadows the engine's pages: {clash}")
    missing = sorted(BOOK_PAGES - book.keys())
    if missing:
        raise FileNotFoundError(f"{folder} lacks {missing}, which the engine's pages link to")
    return engine | book


def _bytes(src: Path) -> bytes:
    data = src.read_bytes()
    if src.parent == PAGES and src.suffix in FILLED:
        data = fill(data.decode("utf-8"), src.name).encode("utf-8")
    elif src.suffix == ".html":
        data = data.replace(IMPRINT_MARK.encode(), IMPRINT.encode())
    return data


def page(name: str) -> bytes | None:
    """The served bytes of one site file, or None when the site has no such file."""
    if name == STAMP:
        path = out_dir() / STAMP
        return path.read_bytes() if path.is_file() else None
    src = _sources().get(name)
    return None if src is None else _bytes(src)


def assemble_site() -> Path:
    """Write every served file to `out_dir()`, and remove any the site no
    longer has (the stamp excepted: it is written separately, from the corpus)."""
    out = out_dir()
    out.mkdir(parents=True, exist_ok=True)
    sources = _sources()
    for old in out.iterdir():
        if old.name not in sources and old.name != STAMP:
            old.unlink()
    for name, src in sorted(sources.items()):
        (out / name).write_bytes(_bytes(src))
    return out


def main() -> int:
    if sys.argv[1:2] == ["--page"]:         # one page, for a server older than the code
        body = page(sys.argv[2])
        if body is None:
            return NO_PAGE
        sys.stdout.buffer.write(body)
        return 0
    out = assemble_site()
    print(f"site: {sum(1 for _ in out.iterdir())} files -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
