"""The proofreading desk is built on GitHub, where there is no database: what
builds it may import nothing that opens one.  (The desk took its Greek face
from the EPUB builder, which came to need the database, and no desk was
rebuilt from 2026-12-27 to 2026-12-29.)"""
import os
import subprocess
import sys
from pathlib import Path

BUILD = """
import sys
from pathlib import Path
sys.modules["wikikit.db.session"] = None          # importing it fails, as it does there
from wikikit.scan import desk, desk_site
out = Path("out")
desk.bundle([], {}, out)
print(sorted(f.name for f in (out / "fonts").iterdir()))
"""


def test_a_desk_is_built_without_a_database(tmp_path):
    (tmp_path / "book.env").write_text("")
    env = {k: v for k, v in os.environ.items() if k != "WIKIKIT_DATABASE_URL"}
    env["WIKIKIT_CORPUS"] = "fixture_book:BARE"
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    r = subprocess.run([sys.executable, "-c", BUILD], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "gfs-didot-regular.woff2" in r.stdout and "Junicode-Regular.woff2" in r.stdout
