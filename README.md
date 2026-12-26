# wikikit

**Turn a scanned reference book or a Wikisource transcription into a digital edition.**
wikikit assembles articles across page breaks, connects cross-references and
keeps track of the printed pages behind each passage. The same edition can
supply a searchable website, an EPUB, a GoldenDict dictionary (MDX), a JSON
dataset and a collection of TEI XML documents.

Try it in [Anthon’s *Classical Dictionary*](https://classicaldictionary.org/article/01-0029-577ff7).
Anthon lists eight people named Achilles. A reference can take you straight
to [the sixth](https://classicaldictionary.org/article/01-0029-577ff7#section-vi),
the son of Peleus. Choose **Scan** to check the passage against the printed page.

## Books built with wikikit

| Book | Starting material | Edition | Source code |
| --- | --- | --- | --- |
| *Encyclopædia Britannica*, Eleventh Edition | Wikisource | [Read](https://britannica11.org/) · [Downloads](https://britannica11.org/download.html) | [britannica-edition](https://github.com/ahaspel/britannica-edition) |
| Anthon’s *Classical Dictionary*, Fourth Edition | Page scans | [Read](https://classicaldictionary.org/) · [Downloads](https://classicaldictionary.org/download.html) | [anthon-edition](https://github.com/ahaspel/anthon-edition) |
| *The Century Dictionary and Cyclopedia* | Page scans | Transcription and proofreading in progress | [century-edition](https://github.com/ahaspel/century-edition) |
| *Dictionary of National Biography* | Wikisource and scans | In preparation | [dnb-edition](https://github.com/ahaspel/dnb-edition) |

Both published editions are free to read online. The download pages offer
free datasets and TEI files, plus paid EPUB and MDX editions.

## Run the engine tests

With Git, [uv](https://docs.astral.sh/uv/) and Python 3.12 or later, run

```sh
git clone https://github.com/ahaspel/wikikit.git
cd wikikit
uv sync
uv run pytest -q tests/unit/test_book_downloads.py
```

Run `uv run pytest` for the full engine suite. The tests use a
[fixture book](tests/fixture_book.py) and temporary SQLite databases.
You can work on the engine without downloading a book or paying for transcription.

## How a book fits together

The engine never asks which book it is building. Each edition has its own
Python package. The edition’s `book.env` file
selects a [Corpus](src/wikikit/corpora.py) profile, for example
`WIKIKIT_CORPUS=anthon:ANTHON`. Run book commands from the edition’s root.
The edition imports the adjacent `wikikit` checkout as an editable dependency.

1. **Read the pages.** Import Wikisource text or use the [scan tools](src/wikikit/scan/)
   to split pages into columns and strips, transcribe them with a vision model
   and compare the readings with the scans at a proofreading desk.
2. **Reconstruct the articles.** The book supplies rules for headings,
   article boundaries and special material. The [pipeline](src/wikikit/pipeline/)
   preserves page locations as it joins the text.
3. **Publish the edition.** Shared tools resolve [references](src/wikikit/xrefs/)
   and produce the [website](src/wikikit/site/), [data](src/wikikit/export/),
   [EPUB](src/wikikit/epub/) and [MDX](src/wikikit/mdx/).

## Start another book

A new edition currently takes Python work and editorial review. Start with
a few pages that include a typical entry, an article crossing a page break
and a difficult reference. Compare the
[Anthon profile](https://github.com/ahaspel/anthon-edition/tree/master/src/anthon)
for scans with the [Britannica profile](https://github.com/ahaspel/britannica-edition/tree/master/src/eb1911)
for Wikisource. Write tests for the book’s conventions in its repository.
Put reusable behaviour and tests that work with the fixture book here.

Keep credentials in the book’s private `.env`. Database operations use
`WIKIKIT_DATABASE_URL`. Paid model transcription uses `ANTHROPIC_API_KEY`.
The [settings](src/wikikit/settings.py) describe how these are loaded.

## License

The code is [MIT licensed](LICENSE). Test fixtures and snapshots that quote
the public-domain 1911 *Britannica* use [Wikisource transcriptions](https://en.wikisource.org/wiki/EB1911)
under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
See each edition for its text and data licenses.
