"""The corpus seam — the ENGINE's side: what a book profile is and how the
engine selects, checks and refuses one.

Every test here runs against `fixture_book`, which holds nothing of any real
book, so none of it can pass because EB1911 happens to be configured.  The
books' own facts — EB1911's page titles and counts, the DNB's five volume
namings — are in test_corpora_books.py.
"""
import dataclasses

import pytest

import fixture_book
from fixture_book import BARE
from wikikit.corpora import KNOWN_DATA, Corpus, current_corpus


@pytest.mark.parametrize("corpus", ["fixture_book:BARE"], indirect=True)
def test_selecting_a_corpus_selects_its_profile(corpus):
    assert current_corpus() is fixture_book.BARE


@pytest.mark.parametrize("corpus,error", [
    ("klingon", ValueError),                       # not module:attribute
    ("klingon:K", ModuleNotFoundError),
    ("fixture_book:NOT_A_BOOK", TypeError),        # not a Corpus
], indirect=["corpus"])
def test_a_book_that_cannot_be_used_is_refused(corpus, error):
    with pytest.raises(error):
        current_corpus()


@pytest.mark.parametrize("corpus", ["fixture_book:BARE"], indirect=True)
def test_boundary_detection_refuses_a_book_it_cannot_read(corpus):
    """A book that names no article detector is refused.

    Running some other book's reader over it would not crash — it would return
    a plausible set of wrong boundaries, which is worse.
    """
    from wikikit.pipeline.stages.super_detect import detect_boundaries
    with pytest.raises(NotImplementedError, match="names no article detector"):
        detect_boundaries(1)


def test_a_plate_hook_comes_whole():
    """A book that can recognize a plate but not name it — or the reverse — is
    refused when the profile is made, not when the first plate turns up."""
    whole = dataclasses.replace(BARE, is_plate=lambda raw: False,
                                plate_title=lambda raw, v, p: "")
    with pytest.raises(ValueError, match="only one of is_plate / plate_title"):
        dataclasses.replace(whole, plate_title=None)
    with pytest.raises(ValueError, match="only one of is_plate / plate_title"):
        dataclasses.replace(BARE, is_plate=lambda raw: False)


def test_every_field_is_read_by_something():
    """No placeholders.

    A declared-but-unread setting invites the next reader to believe it does
    something.
    """
    fields = {f.name for f in dataclasses.fields(Corpus)}
    # data_files / data_dir: read by `data()` and `has_data()`, which the eight
    # book-data readers call (corrections, hyphen map, contributor aliases,
    # xref adjudications, maps, link exceptions, genealogy crops, MDX sample).
    # Branding, via `brand()` / `need()`:
    #   site        mdx.build, epub.front_matter, epub.pack, export.tei,
    #               export.download, mdx.navigation (host check); its path
    #               is `root`, which prefixes every site address (render.inline
    #               site_url, the pages' @@root@@, site.serve)
    #   short_name  the dictionary's title, sample note, help word
    #   file_stem   dictionary_basename (the .mdx/.mdd/.png names)
    #   slug        the dictionary's CSS scope and wrap(), EPUB file name,
    #               corpus / maps / TEI archive names
    #   key_prefix  the dictionary's internal keys (mdx.build)
    #   urn         EPUB identifiers
    #   source_url  EPUB dc:source
    #   search_name the installers' program label (via the manifest `book` block)
    #   concept_doi TEI headers and catalogue, the TEI readme, EPUB dc:relation
    #   cover_volumes  epub.build.install_cover — which builds the cover fits
    #   subtitle, years, article_volumes  the EPUB title page and closing
    #   derived_dir, images_dir  `derived()` / `images()` — every output and
    #               image path in the engine
    #   article_starts  super_detect.detect_boundaries — the boundaries hook
    #   heading_end  elements._title._title_span — where a heading ends
    #   title_end   elements._title._title_span — the title of a book that sets none in bold
    #   title_qualifier  transform_articles.walk_article — what tells namesakes apart
    #   reference_cues  elements._references — the marks of a cross-reference
    #   articles_are_people  elements._people, link_resolver — names told apart as people
    #   cited_names, article_parts  elements._book_refs — the book's own
    #               references, and the numbered parts they point to
    #   parts_apart  render.article — a line of its own for each numbered part
    #   one_alphabet  site.build — the list page browses the volumes as one alphabet
    #   dash_paragraphs  render.article — the paragraphs a book runs on, a dash between
    #   transcription_notice  render.article, export.tei — the line under a heading
    #   transcriber  export.tei, export.download — the TEI edition's credit
    #   topics      export.download, mdx.build — the classified index
    #   topics_scans, topics_note  site.build — what the Topics page says of its
    #               source; link_resolver.load_topic_map reads only a printed index
    #   dataset_name  export.download — the dataset's manifest
    #   author      epub.build — dc:creator
    #   dataset_repo  export.huggingface — where the dataset goes
    #   search_example  epub.build — the full-text search box
    #   own_link     elements/_link.py — the link template that names this book's page
    #   settle_link  link_resolver.LinkResolver — the last word on a transcriber's link
    #   cite_index  link_resolver.LinkResolver — what they mean
    #   article_end, addresses_by_place  super_detect.detect_boundaries — an
    #               article short of the next's start; an address without its title
    #   is_plate, plate_title  detect_boundaries._split_out_plates — the inserts hook
    #   alias_sources  link_resolver._overlay_aliases — the aliases hook
    #   bind_contributors  wikikit.pipeline.post_export — the contributors hook
    #   ancillary   epub.front_matter.book_pages (EPUB + dictionary) — front matter
    #   page_scan, page_scan_url  wikikit.scan.__main__ — a page's scan and its source
    #   page_layout  wikikit.scan.layout.layout_for — what the book declares of a page's layout
    #   page_sections  wikikit.scan.supplied.name_sections — the section names a page keeps
    #   scan_constructs  wikikit.scan.vocabulary.constructs — the book's own transcription markup
    #   supplied_replaces_text_at  source_pages.prefer — the level our page needs to replace text
    #   curly_quotes  preprocess.preprocess — straight quotation marks set curly
    #   curly_singles  preprocess.preprocess — straight single marks and apostrophes set curly
    #   curly_readings  supplied.build_payload — our readings set curly as read
    #   captions_small  supplied.build_payload — our readings' captions set small
    #   text_rules  supplied.book_rules (reassemble, set_page_text, desk.apply_pages)
    #               — the book's own rules for our pages' text
    #   article_pages  volumes.article_ws_range / in_article_range — the walk's span
    #   empty_records  mdx.build (the gate + exclusions), mdx.release (the count)
    #   sampler_volume  the book's deploy — the sampler EPUB it builds and uploads
    #   sample_letter  epub.build --sample, site.serve.download_home — the free letter
    #   work_name, edition_label, monogram, search_key, search_index, analytics_code,
    #   volume_scans_url, contributor_example  site.build.fill — the tokens
    #               of the engine's site pages
    #   site_dir    site.build — the book's own pages, served beside them
    assert fields == {"title_end", "title_qualifier", "article_end", "addresses_by_place",
                      "reference_cues", "articles_are_people", "cited_names", "cite_index", "settle_link", "own_link", "article_parts", "parts_apart", "one_alphabet", "dash_paragraphs", "transcription_notice",
                      "transcriber", "topics", "topics_scans", "topics_note", "dataset_name", "dataset_repo", "search_example", "author",
                      "work_name", "edition_label", "monogram", "search_key", "search_index",
                      "analytics_code", "volume_scans_url", "contributor_example",
                      "site_dir", "text_face", "page_scan", "page_scan_url", "page_layout", "page_sections", "scan_constructs",
                      "supplied_replaces_text_at", "curly_quotes", "curly_singles", "curly_readings",
                      "captions_small", "text_rules", "key", "title", "scan_name", "article_starts",
                      "is_plate", "plate_title", "alias_sources",
                      "bind_contributors", "ancillary",
                      "article_pages", "empty_records", "sampler_volume", "sample_letter",
                      "pages", "raw_dir", "data_files", "data_dir",
                      "site", "short_name", "file_stem", "slug", "key_prefix",
                      "urn", "source_url", "search_name", "concept_doi",
                      "cover_volumes", "subtitle", "years", "article_volumes",
                      "derived_dir", "images_dir", "heading_end"}, (
        "a field was added or removed — is its consumer written?")


def test_a_book_without_a_name_cannot_print_none():
    """A book with no domain yet: asking for one must fail, not print 'None'
    into a published file."""
    with pytest.raises(LookupError):
        dataclasses.replace(BARE, site=None).need("site")
    assert dataclasses.replace(BARE, site="https://fixture.example").need("site") \
        == "https://fixture.example"


def test_book_data_is_declared_at_both_ends(tmp_path):
    """The user's rule: declared, never discovered.  A missing file used to
    read as "no data" — corrections silently unapplied looked exactly like a
    book that needed none."""
    # A book that declares nothing is handed nothing.
    assert not BARE.data_files
    assert not BARE.has_data("corrections.json")
    with pytest.raises(LookupError):
        BARE.data("corrections.json")
    # An engine-side typo cannot quietly turn a feature off.
    with pytest.raises(KeyError):
        BARE.has_data("correction.json")
    # A book-side typo cannot be declared at all.
    with pytest.raises(ValueError):
        dataclasses.replace(BARE, data_files=frozenset({"corections.json"}))
    # Declared but absent is a broken book, not an empty feature.
    ghost = dataclasses.replace(BARE, data_files=frozenset({"maps.json"}), data_dir="no/such/dir")
    with pytest.raises(FileNotFoundError):
        ghost.data("maps.json")
    # Declared and present is found.
    (tmp_path / "maps.json").write_text("{}", encoding="utf-8")
    real = dataclasses.replace(BARE, data_files=frozenset({"maps.json"}), data_dir=str(tmp_path))
    assert real.data("maps.json").is_file()
    assert "maps.json" in KNOWN_DATA


@pytest.mark.parametrize("corpus", ["fixture_book:BARE"], indirect=True)
def test_a_book_reads_from_its_own_directory(corpus):
    """Two books, two trees — the same separation the databases have."""
    from wikikit.source_pages import raw_dir, volume_dir, page_filename
    assert raw_dir().as_posix() == "data/raw/fixture"
    assert volume_dir(2).as_posix() == "data/raw/fixture/vol_02"
    assert page_filename(3, 42) == "vol03-page0042.json"
