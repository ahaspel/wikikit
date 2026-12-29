"""The engine's own font files, for whatever ships them: the EPUB, the MDX and
the proofreading desk.  Kept apart from those builders, which need the book's
database: the desk is built on GitHub, where there is none."""
from pathlib import Path

#: The Greek face's fonts (GFS Didot, the site's own copies), which epub.css's
#: @font-face rules name by bare filename: written beside the stylesheet — the
#: EPUB's OEBPS/, the MDX's .mdd (wikikit.mdx.build), the desk's fonts/.
GREEK_FACE = tuple(str(Path(__file__).resolve().parents[1] / "site" / "pages" / f"gfs-didot-{style}.woff2")
                   for style in ("regular", "italic", "bold", "bold-italic"))
