"""The functions at the edge of a book's site: who is let in, and to what."""
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import wikikit.site

EDGE = Path(wikikit.site.__file__).parent / "edge"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
LET_IN = "Basic cmVhZGVyOnNlc2FtZQ=="
GATE = hashlib.sha256(LET_IN.encode()).hexdigest()


def ask(part, fill, uri, method="GET", **headers):
    code = (EDGE / f"{part}.js").read_text(encoding="utf-8")
    for key, value in fill.items():
        code = code.replace(f"__{key}__", value)
    event = {"request": {"method": method, "uri": uri, "querystring": {"a": {"value": "1"}},
                         "headers": {k.replace("_", "-"): {"value": v} for k, v in headers.items()}}}
    run = subprocess.run(["node", "-e", f"{code}\nconsole.log(JSON.stringify(handler({json.dumps(event)})))"],
                         capture_output=True, text=True, check=True)
    out = json.loads(run.stdout)
    return out.get("statusCode") or out["uri"], out


@pytest.mark.parametrize("gate, header, want", [
    ("unset", LET_IN, 401), (GATE, LET_IN, "/viewer.html"), (GATE, "Basic bm86bm8=", 401), ("", "", "/viewer.html")])
def test_the_gate(gate, header, want):
    more = {"authorization": header} if header else {}
    assert ask("pages", {"GATE": gate}, "/article/01-0073-3b52aa", **more)[0] == want
    assert (ask("pages", {"GATE": gate}, "/data/articles/index.json")[0] == 401) == bool(gate)


def test_www_goes_to_the_one_address():
    got, out = ask("pages", {"GATE": ""}, "/index.html", host="www.fixture.example")
    assert got == 301 and out["headers"]["location"]["value"] == "https://fixture.example/index.html?a=1"


@pytest.mark.parametrize("method, uri, want", [
    ("POST", "/indexes/book/search", "/indexes/book/search"), ("GET", "/health", "/health"),
    ("POST", "/indexes/other/search", 403), ("GET", "/keys", 403), ("DELETE", "/indexes/book", 403),
    ("POST", "/indexes/book/documents", 403), ("POST", "/indexes/book/search/../../../keys", 403)])
def test_search_lets_through_the_one_call_the_site_makes(method, uri, want):
    assert ask("search", {"INDEX": "book"}, "/search-api" + uri, method=method)[0] == want
