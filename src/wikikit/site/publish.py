"""Send a built book to its site (wikikit.site.hosting makes the site).

    P="uv run --no-sync --with boto3 python -m wikikit.site.publish"
    $P                  say what would be sent; change nothing
    $P --search         index it on the search server, and print its search key
    $P --apply          send the files that differ, then refresh the CDN

The search key it prints is PUBLIC, and goes in the book's profile
(`Corpus.search_key`): it can search this one index and do nothing else.  The
server's master key is used there and never leaves it.

It deletes nothing: a file the build no longer has is named, and stays.
"""
import argparse
import gzip
import hashlib
import json
import mimetypes
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import boto3

import wikikit.markers
from wikikit.corpora import book_root, current_corpus
from wikikit.site import stamp
from wikikit.site.build import assemble_site
from wikikit.site.hosting import Host
from wikikit.site.serve import download_home

HERE = Path(__file__).resolve().parent
# What each kind of file tells a browser.  The pages and the lists are rewritten
# at every send and read together, so they are always asked for afresh; an
# article is asked for by its build's stamp, so it can be kept for good.
FRESH = "no-cache"
KEPT = "public, max-age=31536000, immutable"
SHORT = "public, max-age=300, must-revalidate"
FONT = "public, max-age=2592000"
LISTS = ("volumes", "scan_map", "printed_pages", "printed_pages_leaf", "classified_toc", "life_dates", "fm_first_content")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/markdown", ".md")


class File(NamedTuple):
    key: str
    path: Path
    cache: str
    zipped: bool = False       # stored gzipped: CloudFront zips nothing over 10 MB

    def body(self) -> bytes:
        data = self.path.read_bytes()
        return gzip.compress(data, 9, mtime=0) if self.zipped else data


def files() -> list[File]:
    """Everything the site serves, the pages last: a page never arrives before
    what it asks for."""
    corpus = current_corpus()
    articles = corpus.derived("articles")
    rows = json.loads((articles / "index.json").read_text(encoding="utf-8"))
    built = {r["filename"] for r in rows}
    lost = [name for name in built if not (articles / name).is_file()]
    if lost or not built:
        sys.exit(f"STOPPED: {len(lost)} of {len(built)} listed articles have no file: build the book again")
    if not corpus.search_key:
        sys.exit("STOPPED: the book has no search_key yet (--search prints it)")
    out = [File(f"data/scans/{p.name}", p, SHORT) for p in sorted(corpus.derived("scans").glob("*.jpg"))]
    images = corpus.images()
    out += [File(f"data/images/{p.relative_to(images).as_posix()}", p, SHORT)
            for p in sorted(images.rglob("*")) if p.is_file()]
    # the articles, then the addresses of any joined to others, each leading to its own
    moved = [p.name for p in sorted(corpus.derived("moved").glob("*.json"))]
    out += [File(f"data/articles/{name}", home / name, KEPT if name in built else FRESH,
                 zipped=name == "index.json")
            for home, names in ((articles, (*sorted(built), "contributors.json", "index.json")),
                                (corpus.derived("moved"), moved))
            for name in names if (home / name).is_file()]
    out += [File(f"data/{name}.json", corpus.derived(f"{name}.json"), FRESH)
            for name in LISTS if corpus.derived(f"{name}.json").is_file()]
    if corpus.has_data("maps.json"):
        out.append(File("data/maps.json", corpus.data("maps.json"), FRESH))
    site = assemble_site()
    offered = {name: book_root() / folder / name for name, folder in download_home().items()}
    out += [File(f"download/{name}", p, FRESH) for name, p in offered.items() if p.is_file()]
    page = site / "download.html"
    unbuilt = [name for name in re.findall(r'href="/download/([^"]+)"', page.read_text(encoding="utf-8") if page.is_file() else "")
               if name not in offered or not offered[name].is_file()]
    if unbuilt:
        sys.exit(f"STOPPED: the Download page offers what is not built: {', '.join(unbuilt)}")
    stamp.main()
    order = (".woff2", ".txt", ".svg", ".jpg", ".png", ".css", ".js", ".html")
    out += [File(p.name, p, FONT if p.suffix == ".woff2" else FRESH)
            for p in sorted(site.iterdir(), key=lambda p: (order.index(p.suffix), p.name))]
    return out


def send(apply: bool) -> None:
    host = Host(apply=False)
    want = files()
    untyped = [f.key for f in want if mimetypes.guess_type(f.key)[0] is None]
    if untyped:
        sys.exit(f"STOPPED: no content type for {', '.join(untyped)}")
    there = {}
    for page in host.s3.get_paginator("list_objects_v2").paginate(Bucket=host.domain):
        there.update({o["Key"]: o["ETag"].strip('"') for o in page.get("Contents", [])})
    with ThreadPoolExecutor(8) as pool:
        sums = list(pool.map(lambda f: hashlib.md5(f.body()).hexdigest(), want))
    new = [f for f, md5 in zip(want, sums) if there.get(f.key) != md5]
    size = sum(f.path.stat().st_size for f in new) / 1e6
    print(f"{host.domain}: {len(want):,} files, {len(new):,} to send ({size:,.0f} MB)")
    stale = sorted(there.keys() - {f.key for f in want})
    if stale:
        print(f"  {len(stale)} there and no longer in the build, left alone: {', '.join(stale[:5])} …")
    if not apply or not new:
        return
    distribution = host.find_distribution()
    if distribution is None:
        sys.exit("STOPPED: the site is not set up yet (wikikit.site.hosting)")

    def put(f: File) -> None:
        kind = mimetypes.guess_type(f.key)[0]
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        host.s3.put_object(Bucket=host.domain, Key=f.key, Body=f.body(), ContentType=kind,
                           CacheControl=f.cache, **({"ContentEncoding": "gzip"} if f.zipped else {}))
    pages = [f for f in new if "/" not in f.key]
    with ThreadPoolExecutor(8) as pool:
        for i, _ in enumerate(pool.map(put, [f for f in new if "/" in f.key]), 1):
            if i % 1000 == 0:
                print(f"  {i:,} sent")
    for f in pages:
        put(f)
    host.cf.create_invalidation(DistributionId=distribution["Id"], InvalidationBatch={
        "Paths": {"Quantity": 1, "Items": ["/*"]},
        "CallerReference": hashlib.sha256("".join(sums).encode() + os.urandom(8)).hexdigest()})
    print(f"  sent {len(new):,}; the CDN is refreshing (a minute or two)")


def index_search() -> None:
    corpus = current_corpus()
    index = corpus.need("search_index")
    server, key = os.environ.get("SEARCH_HOST"), os.environ.get("EC2_KEY")
    if not server or not key:
        sys.exit("SEARCH_HOST and EC2_KEY (the path of the server's key file) must be set")
    ssh = ["-i", key, "-o", "BatchMode=yes"]
    at, folder = f"ec2-user@{server}", f"search-{index}"
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "bundle.tgz"
        with tarfile.open(bundle, "w:gz") as tar:
            tar.add(corpus.derived("articles"), "articles")
            for p in (HERE / "index_search.py", HERE / "search_key.py", Path(wikikit.markers.__file__)):
                tar.add(p, p.name)
        subprocess.run(["scp", *ssh, bundle.name, f"{at}:{folder}.tgz"], cwd=tmp, check=True)
    # A folder of its own: the other books' articles and programs are beside it.
    # Last time's copies go first, or an article since joined to another is still found.
    subprocess.run(["ssh", *ssh, at, f"""set -eu
      test "$(df --output=avail -m / | tail -1)" -gt 800 || {{ echo 'STOPPED: under 800 MB free'; exit 1; }}
      mkdir -p {folder} && rm -rf {folder}/articles && tar -xzf {folder}.tgz -C {folder} && rm {folder}.tgz && cd {folder}
      export MEILI_MASTER_KEY="$(cat ~/.meili_master_key)" MEILI_INDEX={index} ARTICLES_DIR=articles
      python3 index_search.py && python3 search_key.py"""], check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--search", action="store_true")
    args = ap.parse_args()
    if args.search:
        index_search()
    else:
        send(args.apply)


if __name__ == "__main__":
    main()
