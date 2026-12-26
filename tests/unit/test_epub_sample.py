"""The free sample of a one-volume book: one letter's articles, accents aside."""
import json

from wikikit.epub import build


def test_the_sample_is_the_articles_under_its_letter(tmp_path, monkeypatch):
    titles = ["Homērus", "Ȟades", "Ægyptus", "Leander", "Hercŭles"]
    for n, title in enumerate(titles, 1):
        (tmp_path / f"01-{n:04d}-abc.json").write_text(json.dumps({"title": title}), encoding="utf-8")
    (tmp_path / "index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(build, "ARTICLES_DIR", str(tmp_path))
    assert build.sample_stems("H") == ["01-0001-abc", "01-0002-abc", "01-0005-abc"]
