"""The proofreading desk on GitHub Pages: one desk, every book.

A static page per person (desk/<person>/), each showing that person's next
pages not yet proofread, from their own branch.  A save at the desk commits
the page as the person left it to `desk/inbox/<page id>.json` on their branch;
"Send" commits `desk/send.json`, and the desk workflow
(wikikit's .github/workflows/desk.yml, or the book's own) applies the inbox to
data/supplied, commits it to the branch, and rebuilds every person's desk.

The page is `desk_page.html`, the same for every book but for its slots:
@@NAME@@ and @@KEY@@ (what the browser stores is kept under), @@CSS@@ (the
book's desk.css: its faces and what its print does that others' does not), and
@@HELP@@ (what its proofreader is told besides).  A book says who it is with a
`DeskBook` and hands `main` its command line (its tools/desk.py):

    site OUT PERSON BRANCH [--each N] [--send-id ID]
        -> OUT: PERSON's next N pages not yet proofread (default 20), from the
           first page of the text on, in the book's order — the volume they
           chose at the desk first (`PREFS`, on their branch): desk.json, page
           scans, figure copies, desk_render.js, the desk (index.html) and
           site.json (whose desk it is, and the send it answers)
    index OUT
        -> OUT/index.html: the list of everyone's desks
    apply SRC [VOL:PAGE[-PAGE] ...]
        SRC is a folder of saved pages, one <page id>.json each (the desk's
        inbox), or a file {"pages": {<page id>: row}}: each page takes its
        text as the proofreader left it, proofread once they checked it.
        Pages named (8:18-23) limit it to those
    give PERSON VOL:PAGE[-PAGE] ...
        these pages are PERSON's to proofread from now on: all but any already
        proofread, which stay with whoever did them
    serve [PORT] [VOL:PAGE[-PAGE] ... | FILE]
        the desk on this computer (wikikit.scan.desk_serve), every page of the
        text or those named, in the book's order whoever's they are; FILE is a
        page of links to the desk (/desk#VOL-PAGE...), whose pages are shown.
        A save writes the page here, with no branch or send between
"""
from __future__ import annotations

import html
import json
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from wikikit.scan import desk, supplied

#: The desk itself, its slots unfilled.
PAGE = Path(__file__).with_name("desk_page.html")
#: person -> their branch: everyone with a desk.
PEOPLE = Path("desk/people.json")
#: A person's own choices at the desk, on their branch (the desk writes it):
#: {"volume": N} — their pages of volume N first, then the rest in the book's
#: order (alaemmle, 2026-12-02: to proofread vol. 9 while vol. 8's mis-cut
#: pages were read again).
PREFS = Path("desk/prefs.json")

#: Told only to the proofreaders of a book of several volumes.
_VOLUMES_HELP = """\
      <p><b>Start from.</b> With pages waiting in more than one volume, choose which your desk gives you first;
      it takes effect when the desk is next rebuilt, at your next Send.</p>
"""


@dataclass(frozen=True)
class DeskBook:
    """What the desk asks of a book."""
    #: as its desk is titled ("Century"), and in lower case what the
    #: proofreader's browser keeps their token and choices under
    name: str
    #: the repository the desk commits to
    repo: str
    #: the page as the book numbers it, for the desk's list
    label: Callable[[int, int], str]
    scan: Callable[[int, int], Image.Image]
    #: the book's own styles (its desk.css)
    css: Path
    #: volume -> the first page of its text: the front matter waits until the
    #: text is done
    starts: dict[int, int]
    flags: Callable[[dict], dict] | None = None
    #: what a bold run opening a paragraph holds when a sense opens, not an
    #: entry: the desk hangs an entry's first line, as the book prints it.
    #: None: a book whose entries do not hang
    sense_number: str | None = None
    #: palette groups besides the book's notation (`desk.bundle`)
    keys: tuple[dict, ...] = ()
    #: help paragraphs of the book's own (HTML)
    help: str = ""
    several_volumes: bool = False


def desk_page(book: DeskBook) -> str:
    """The desk as published for this book: every slot filled."""
    page = PAGE.read_text(encoding="utf-8")
    for slot, value in {
            "NAME": html.escape(book.name), "KEY": book.name.lower(),
            "CSS": book.css.read_text(encoding="utf-8"),
            "HELP": (_VOLUMES_HELP if book.several_volumes else "") + book.help}.items():
        page = page.replace(f"@@{slot}@@", value)
    if "@@" in page:
        raise ValueError(f"{PAGE.name}: a slot left unfilled")
    return page


def _pages() -> list[tuple[int, int]]:
    return sorted((int(f.parent.name[4:]), int(f.stem[-4:]))
                  for f in Path(supplied.path_for(1, 1)).parent.parent.glob("vol_*/*.json"))


def waiting(book: DeskBook, who: str) -> list[tuple[int, int]]:
    """`who`'s pages not yet proofread, in the book's order, from the first
    page of the text on.  A leaf without text (level 0) has nothing to
    proofread."""
    pool = PEOPLE.with_name("volunteers.json")
    reserved = named_pages(json.loads(pool.read_text(encoding="utf-8"))["pages"]) if pool.exists() else set()
    return [k for k in _pages() if k not in reserved and k[1] >= book.starts.get(k[0], 1)
            and (p := supplied.read(*k)) and supplied.owner(p) == who and 0 < supplied.level(p) < 3]


def prefs() -> dict:
    try:
        return json.loads(PREFS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def site(book: DeskBook, out: Path, person: str, branch: str, each: int, send_id: str | None) -> None:
    pending = waiting(book, person)
    volumes = sorted({v for v, _ in pending})
    first = prefs().get("volume")
    if first in volumes:
        pending = [k for k in pending if k[0] == first] + [k for k in pending if k[0] != first]
    keys = pending[:each]
    shutil.rmtree(out, ignore_errors=True)
    path = desk.bundle(keys, {k: book.scan(*k) for k in keys}, out, flags=book.flags, label=book.label,
                       people=[person], keys=book.keys)
    shutil.copyfile(desk.DESK_RENDER_JS, out / "desk_render.js")
    (out / "index.html").write_text(desk_page(book), encoding="utf-8", newline="\n")
    built = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (out / "site.json").write_text(json.dumps({
        "repo": book.repo, "branch": branch, "person": person, "built_at": built,
        "send_id": send_id, "waiting": len(pending),
        # the volumes they have pages waiting in, and the one they chose to begin with
        "volumes": {v: sum(1 for k in pending if k[0] == v) for v in volumes},
        "first_volume": first if first in volumes else None,
        "sense_number": book.sense_number}, indent=1), encoding="utf-8")
    labels = [pg["label"] for pg in json.loads(path.read_text(encoding="utf-8"))["pages"]]
    print(f"{person} ({branch}): {len(keys)} of {len(pending)} waiting"
          + (f", {labels[0]} to {labels[-1]}" if labels else ""))


def index(book: DeskBook, out: Path) -> None:
    people = json.loads(PEOPLE.read_text(encoding="utf-8"))
    title = f"{html.escape(book.name)} Proofreading Desk"
    rows = "\n".join(f'<li><a href="{html.escape(p)}/">{html.escape(p)}</a></li>' for p in sorted(people))
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><meta name=viewport content=\"width=device-width,initial-scale=1\">"
        f"<title>{title}</title>"
        "<style>body{font:17px/1.5 system-ui,sans-serif;margin:2em 16px;max-width:40em}</style>"
        f"<h1>{title}</h1><p>Whose desk?</p><ul>{rows}</ul>", encoding="utf-8")


def named_pages(args: list[str]) -> set[tuple[int, int]]:
    """VOL:PAGE[-PAGE] arguments -> {(vol, leaf)}: 8:13-17 is vol 8 leaves 13 to 17."""
    named = set()
    for a in args:
        vol, _, pages = a.partition(":")
        first, _, last = pages.partition("-")
        named |= {(int(vol), p) for p in range(int(first), int(last or first) + 1)}
    return named


def apply(src: Path, only: set[tuple[int, int]] | None = None) -> None:
    rows = {}
    if src.is_file():
        rows = json.loads(src.read_text(encoding="utf-8"))["pages"]
    else:
        for f in sorted(src.glob("*.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            rows[f.stem] = doc.get("data", doc)
    if only:
        rows = {pid: row for pid, row in rows.items() if (int(pid[1:3]), int(pid[5:9])) in only}
        missing = {supplied.page_id(v, p) for v, p in only} - set(rows)
        if missing:
            print("not in the export:", ", ".join(sorted(missing)))
    for line in desk.apply_pages(rows) or ["no page changed"]:
        print(line)


def give(person: str, pages: set[tuple[int, int]]) -> None:
    """These pages are `person`'s to proofread; one already proofread, or not
    yet transcribed, is left as it is and said."""
    if person not in json.loads(PEOPLE.read_text(encoding="utf-8")):
        raise SystemExit(f"{person} has no desk: add them to {PEOPLE.as_posix()} first")
    given, done, absent = 0, [], []
    for vol, pg in sorted(pages):
        if not supplied.path_for(vol, pg).exists():
            absent.append(f"{vol}:{pg}")
            continue
        payload = supplied.read(vol, pg)
        if supplied.level(payload) >= 3:
            done.append(f"{vol}:{pg}")
        elif supplied.owner(payload) != person:
            p = payload["provenance"]
            p["owner"] = person
            if person == p.get("fetched_by"):
                del p["owner"]
            supplied.write(payload)
            given += 1
    print(f"{given} page(s) given to {person}")
    for why, which in (("proofread already", done), ("not transcribed", absent)):
        if which:
            print(f"  {why}, left alone: {', '.join(which)}")


def desk_here(book: DeskBook, port: int, args: list[str]) -> None:
    import re
    import subprocess

    from wikikit.scan.desk_serve import serve_desk
    if len(args) == 1 and Path(args[0]).is_file():
        only = {(int(v), int(p)) for v, p in
                re.findall(r"/desk#(\d+)-(\d+)", Path(args[0]).read_text(encoding="utf-8"))}
    else:
        only = named_pages(args)
    pages = [k for k in _pages() if (k in only if only else k[1] >= book.starts.get(k[0], 1))]
    who = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True).stdout.strip()
    print(f"{len(pages)} pages", flush=True)
    serve_desk(lambda: pages, book.label, port, who or "proofreader", links=False)


def main(book: DeskBook, args: list[str], doc: str | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if args[:1] == ["site"] and len(args) >= 4:
        out, person, branch, rest = Path(args[1]), args[2], args[3], args[4:]
        opts = dict(zip(rest[::2], rest[1::2]))
        site(book, out, person, branch, int(opts.get("--each", 20)), opts.get("--send-id") or None)
    elif args[:1] == ["index"] and len(args) == 2:
        index(book, Path(args[1]))
    elif args[:1] == ["apply"] and len(args) >= 2:
        apply(Path(args[1]), named_pages(args[2:]))
    elif args[:1] == ["give"] and len(args) >= 3:
        give(args[1], named_pages(args[2:]))
    elif args[:1] == ["serve"]:
        port = int(args[1]) if len(args) > 1 and args[1].isdigit() else 8020
        desk_here(book, port, [a for a in args[1:] if not a.isdigit()])
    else:
        print(doc or __doc__)
        return 2
    return 0
