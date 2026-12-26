"""A single-volume build wears its own cover, when the book has one."""
import pytest
from PIL import Image

import wikikit.corpora as corpora
from wikikit.epub.build import install_cover


class Book:
    key = "book"
    cover_volumes = frozenset({1})

    def __init__(self, root, names):
        self.root, self.names = root, names

    def has_data(self, name):
        return name in self.names

    def data(self, name):
        assert name in self.names
        return self.root / name


@pytest.fixture
def book(tmp_path, monkeypatch):
    Image.new("RGB", (10, 16)).save(tmp_path / "epub_cover.jpg")
    Image.new("RGB", (20, 32)).save(tmp_path / "epub_cover_volume.jpg")

    def use(*names):
        monkeypatch.setattr(corpora, "current_corpus", lambda: Book(tmp_path, names))
        return tmp_path / "out.jpg"
    return use


def test_each_build_takes_its_own_cover(book):
    out = book("epub_cover.jpg", "epub_cover_volume.jpg")
    assert install_cover(out) == (10, 16)
    assert install_cover(out, [1]) == (20, 32)


def test_one_cover_serves_both(book):
    assert install_cover(book("epub_cover.jpg"), [1]) == (10, 16)


def test_a_volume_without_a_cover_stops_the_build(book):
    with pytest.raises(SystemExit):
        install_cover(book("epub_cover.jpg", "epub_cover_volume.jpg"), [2])
