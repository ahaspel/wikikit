"""The Download page may offer only what the publisher will send."""
import pytest

pytest.importorskip("boto3")   # the publisher asks for it on demand
from wikikit.site import publish  # noqa: E402


@pytest.fixture
def book(tmp_path, monkeypatch):
    from types import SimpleNamespace
    (tmp_path / "articles").mkdir()
    (tmp_path / "articles/index.json").write_text('[{"filename": "a.json"}]', encoding="utf-8")
    (tmp_path / "articles/a.json").write_text("{}", encoding="utf-8")
    site = tmp_path / "site"
    site.mkdir()
    (site / "download.html").write_text('<a href="/download/x-tei.tar.gz">TEI</a>', encoding="utf-8")
    monkeypatch.setattr(publish, "current_corpus", lambda: SimpleNamespace(
        derived=lambda *p: tmp_path.joinpath(*p), images=lambda: tmp_path / "images",
        search_key="k", has_data=lambda _: False))
    monkeypatch.setattr(publish, "assemble_site", lambda: site)
    monkeypatch.setattr(publish, "stamp", SimpleNamespace(main=lambda: None))
    monkeypatch.setattr(publish, "book_root", lambda: tmp_path)
    monkeypatch.setattr(publish, "download_home", lambda: {"x-tei.tar.gz": ".", "x-maps.tar.gz": "."})
    return tmp_path


def test_a_built_download_is_sent_and_an_unbuilt_one_is_not(book):
    (book / "x-tei.tar.gz").write_bytes(b"tei")
    assert [f.key for f in publish.files() if f.key.startswith("download/")] == ["download/x-tei.tar.gz"]


def test_the_page_may_not_offer_what_is_not_built(book):
    with pytest.raises(SystemExit, match="x-tei.tar.gz"):
        publish.files()
