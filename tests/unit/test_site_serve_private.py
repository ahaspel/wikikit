"""The local server answers this machine only, and gives out no hidden file."""
import http.client
import threading
from types import SimpleNamespace

import pytest

import wikikit.site.serve as V


@pytest.fixture
def port(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("KEY=secret")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("secret")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / ".hidden").write_text("secret")
    (tmp_path / "data" / "plain.txt").write_text("plain")
    monkeypatch.setattr(V, "book_root", lambda: tmp_path)
    monkeypatch.setattr(V, "current_page", lambda name: None)
    monkeypatch.setattr(V, "current_corpus", lambda: SimpleNamespace(
        root="", key="t", slug=None, derived=lambda *a: tmp_path / "derived",
        images=lambda *a: tmp_path / "images", data=lambda *a: tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    made = []

    class Server(V.Server):
        def __init__(self, address, handler):
            super().__init__((address[0], 0), handler)
            made.append(self)
            ready.set()

    ready = threading.Event()
    monkeypatch.setattr(V, "Server", Server)
    threading.Thread(target=V.serve, args=(0,), daemon=True).start()
    assert ready.wait(10)
    assert made[0].server_address[0] == "127.0.0.1"
    yield made[0].server_address[1]
    made[0].shutdown()


def _get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    return r.status, r.read()


@pytest.mark.parametrize("path", ["/.env", "/%2Eenv", "/x/../.env", "/.env?a=1", "/.env/", "/.git/config",
                                  "/.git/", "/data/.hidden", "/ENV~1", "/data/%5C..%5C.env", "/.env::$DATA"])
def test_a_hidden_file_is_not_served(port, path):
    status, body = _get(port, path)
    assert status in (404, 301) and b"secret" not in body      # 301: the bad part dropped, a folder asked for


def test_an_ordinary_file_still_is(port):
    assert _get(port, "/data/plain.txt") == (200, b"plain")
