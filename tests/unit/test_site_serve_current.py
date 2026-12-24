"""A server older than the code still serves pages by the code as it is now."""
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import wikikit.site.serve as V


def test_the_code_as_it_was_at_the_start_is_used_directly(monkeypatch):
    monkeypatch.setattr(V, "page", lambda name: b"here")
    monkeypatch.setattr(V, "STARTED", V.time.time() + 3600)
    assert V.current_page("index.html") == b"here"


@pytest.mark.parametrize("code, want", [(0, b"fresh"), (V.NO_PAGE, None)])
def test_changed_code_is_asked_in_a_process_of_its_own(monkeypatch, code, want):
    monkeypatch.setattr(V, "STARTED", 0)
    monkeypatch.setattr(V, "book_root", lambda: Path("."))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=code, stdout=b"fresh", stderr=b""))
    assert V.current_page("index.html") == want


def test_its_failure_is_raised_not_served_empty(monkeypatch):
    monkeypatch.setattr(V, "STARTED", 0)
    monkeypatch.setattr(V, "book_root", lambda: Path("."))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout=b"", stderr=b"KeyError: analytics"))
    with pytest.raises(RuntimeError, match="analytics"):
        V.current_page("index.html")
