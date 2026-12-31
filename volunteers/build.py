"""Bundle an edition's explicitly reserved pages, from that edition's root."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import sys
from wikikit.scan import desk, supplied, desk_site


def build(directory):
    config = json.loads(Path("desk/volunteers.json").read_text(encoding="utf8"))
    slug = config["id"]
    if not re.fullmatch("[a-z][a-z0-9-]{1,40}", slug) or not 1 <= config["batch"] <= 5:
        raise ValueError("Invalid book ID or batch size")
    book = runpy.run_path("tools/desk.py")[config["profile"]]
    out = directory / "public" / "volunteer" / slug
    pages = sorted(desk_site.named_pages(config["pages"]))
    if not pages:
        raise ValueError("No pages selected")
    sources = {}
    for v, p in pages:
        data = supplied.read(v,p)
        if (supplied.owner(data) != config["from"] or supplied.level(data) != 1
                or data["provenance"].get("page_edited") or p < book.starts.get(v,1)):
            raise ValueError(f"{v}:{p} is not available from this owner")
        path = supplied.path_for(v,p).resolve().relative_to(Path.cwd())
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        sources[supplied.page_id(v,p)] = dict(path=path.as_posix(), digest=hashlib.sha256(raw).hexdigest())
        if path.is_absolute() or ".." in path.parts or not path.as_posix().startswith("data/supplied/"):
            raise ValueError(path)
    class Scans:
        def __getitem__(self, key):
            return book.scan(*key)
    bundle = desk.bundle(pages, Scans(), out, flags=book.flags, label=book.label, keys=book.keys)
    for page in json.loads(bundle.read_text(encoding="utf8"))["pages"]:
        sources[page["id"]]["label"] = page["label"]
    shutil.copyfile(desk.DESK_RENDER_JS, out/"desk_render.js")
    html = desk_site.desk_page(book)
    html = html.replace('<script src="desk_render.js">','<script src="../../volunteer.js?v=saved"></script>\n<script src="desk_render.js">')
    html = html.replace("change token", "Sign out").replace("Send checked pages and get more", "Submit for review")
    start = html.index("Every save goes straight")
    end = html.index("</p>",html.index("<p><b>Sending.",start))
    html = html[:start] + ("Save keeps your work private for seven days from your last save. "
                    "After saving, choose <b>Get another page</b> to keep going, up to five pages. "
                    "Select a saved page to reopen it and revise your work. "
                    "You can return an unused extra page before saving it. "
                    "Submit for review marks every saved page as checked and makes your corrections and GitHub name public. "
                    "Pages you haven’t saved stay on the desk. "
                    "Choose <b>Get another page</b> again to start a new batch while an editor reviews your work.") + html[end:]
    html = html.replace('<h1>', '<a href="../../volunteer.html">All books</a><h1>',1)
    (out/"desk.html").write_text(html,encoding="utf8")
    (out/"site.json").write_text(json.dumps(dict(volunteer=slug,repo=book.repo,sense_number=book.sense_number)))
    record = {k: config[k] for k in ("title","description","batch","open","base")}
    record.update(repo=book.repo,pages=sources)
    (directory/f"{slug}.json").write_text(json.dumps(record,ensure_ascii=False),encoding="utf8")
    print(slug, len(pages), "pages")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
