"""Fetch a volume's pages from Wikisource into one JSON file per page.

BATCHED, because the arithmetic forces it.  The MediaWiki API returns up to 50
pages per query; asking one at a time with a three-second delay costs 28 hours
for the DNB's 33,824 pages and 24 for the Britannica's 29,000.  Fifty at a time
with a delay between BATCHES is both faster and politer per page: the same work
becomes ~680 requests instead of ~34,000.

Politeness is not just the delay.  `maxlag=5` asks the API to refuse us when its
replicas are lagging, which is the documented way to be a good citizen — it
means a busy Wikisource sheds our load rather than us noticing later, if at all.

The API also counts requests, about 500 to the hour however slowly they come, and
answers 429 once they are spent; so the run rests for five minutes every 450.

    python -m wikikit.pipeline.fetch_wikisource_pages --all
    python -m wikikit.pipeline.fetch_wikisource_pages --all --outdir data/raw/fresh

The second takes a copy beside the book's own pages, one ``vol_<NN>`` directory
a volume, to compare before anything is replaced.  The output is one
`vol<NN>-page<NNNN>.json` per page, `{volume, page_number, source, title,
raw_text}`, which `import_wikisource_pages.py` reads.  Existing files are
skipped, so a run resumes where the last one stopped.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import requests

from wikikit.corpora import current_corpus
from wikikit.source_pages import page_filename, volume_dir

API_URL = "https://en.wikisource.org/w/api.php"

HEADERS = {
    "User-Agent": "wikikit/0.2 (Wikisource page fetcher)",
    "Accept": "application/json",
}

BATCH = 50               # the API's limit for anonymous queries
DELAY = 6.0              # between batches: at one a second the API refused the 14th (2026-12-27)
RATE_LIMIT_WAIT = 120    # after a 429 that does not say how long; doubled each time
MAX_RETRIES = 6
REST_EVERY = 450         # requests; the API allows ~500 to the hour
REST = 300               # seconds

_requests_made = 0


def fetch_batch(volume: int, page_numbers: list[int]) -> dict[int, str]:
    """Wikitext for up to ``BATCH`` pages of one volume, keyed by page number.

    A page that does not exist comes back as the empty string, not as a missing
    key: a gap in a scan is a fact about the book, and recording it as an empty
    page is how the importer and every later count stay aligned with the volume.
    """
    corpus = current_corpus()
    by_title = {corpus.page_title(volume, n): n for n in page_numbers}
    params = {
        "action": "query",
        "prop": "revisions",
        "rvslots": "main",
        "rvprop": "content",
        "titles": "|".join(by_title),
        "format": "json",
        "formatversion": "2",
        "maxlag": 5,
    }

    global _requests_made
    for attempt in range(MAX_RETRIES):
        if _requests_made and _requests_made % REST_EVERY == 0:
            print(f"  {_requests_made} requests made, resting {REST // 60} min...", flush=True)
            time.sleep(REST)
        _requests_made += 1
        response = requests.get(API_URL, params=params, headers=HEADERS, timeout=90)
        if response.status_code == 429:
            asked = response.headers.get("Retry-After", "")
            wait = max(int(asked) if asked.isdigit() else 0, RATE_LIMIT_WAIT * 2 ** attempt)
            print(f"  Rate limited (Retry-After: {asked or 'not given'}), "
                  f"sleeping {wait}s...", flush=True)
            time.sleep(wait)
            continue
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code} for a batch of "
                               f"{len(page_numbers)} in volume {volume}")
        data = response.json()
        # maxlag is reported as an error, not a status code.
        if data.get("error", {}).get("code") == "maxlag":
            wait = int(float(data["error"].get("lag", 5))) + 5
            print(f"  Replicas lagging, waiting {wait}s...")
            time.sleep(wait)
            continue
        break
    else:
        raise RuntimeError(f"still rate-limited after {MAX_RETRIES} attempts "
                           f"(volume {volume})")

    out: dict[int, str] = {}
    # `normalized` maps what we asked for to what the API calls it; without
    # following it, a title the API rewrites silently loses its page.
    canonical = {n["to"]: n["from"] for n in data.get("query", {}).get("normalized", [])}
    for page in data.get("query", {}).get("pages", []):
        title = canonical.get(page["title"], page["title"])
        number = by_title.get(title)
        if number is None:
            continue
        if page.get("missing"):
            out[number] = ""
            continue
        try:
            out[number] = page["revisions"][0]["slots"]["main"]["content"]
        except (KeyError, IndexError):
            out[number] = ""

    absent = set(page_numbers) - set(out)
    if absent:
        raise RuntimeError(f"volume {volume}: the API returned nothing at all for "
                           f"{len(absent)} requested page(s), e.g. {sorted(absent)[:5]}")
    return out


def fetch_volume(volume: int, start: int, end: int, outdir: Path,
                 limit: int = 0) -> int:
    """One volume's pages into ``outdir``.  Returns how many were written."""
    corpus = current_corpus()
    outdir.mkdir(parents=True, exist_ok=True)

    def path_for(n: int) -> Path:
        return outdir / page_filename(volume, n)

    wanted = [n for n in range(start, end + 1) if not path_for(n).exists()]
    if limit:
        wanted = wanted[:limit]

    have = (end - start + 1) - len(wanted)
    print(f"  volume {volume:>2}  {corpus.scan_name(volume)}")
    print(f"            {len(wanted)} to fetch, {have} already present")
    if not wanted:
        return 0

    written = 0
    for i in range(0, len(wanted), BATCH):
        for number, raw in sorted(fetch_batch(volume, wanted[i:i + BATCH]).items()):
            path_for(number).write_text(
                json.dumps({
                    "volume": volume,
                    "page_number": number,
                    "source": "wikisource",
                    "title": corpus.page_title(volume, number),
                    "raw_text": raw,
                }, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            written += 1
        print(f"            {written}/{len(wanted)}", flush=True)
        if i + BATCH < len(wanted):
            time.sleep(DELAY)
    print(f"            {written}/{len(wanted)} written        ")
    return written


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--volume", type=int,
                        help="One volume.  Omit with --all for the whole book.")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--end", type=int,
                        help="Defaults to the volume's page count from the corpus profile.")
    parser.add_argument("--outdir", type=Path,
                        help="Where the vol_<NN> directories go.  Defaults to the "
                             "book's own, data/raw/<corpus>.")
    parser.add_argument("--all", action="store_true",
                        help="Every volume in the corpus, in order.")
    parser.add_argument("--limit", type=int, default=0,
                        help="Max pages per volume this invocation (0 = no limit)")
    args = parser.parse_args()

    corpus = current_corpus()
    if not args.all and args.volume is None:
        raise SystemExit("give --volume N, or --all for the whole book")

    volumes = corpus.volumes if args.all else [args.volume]
    # The page count is the corpus profile's job.  It used to be a bash array in
    # fetch_all.sh, which could not be tested and did not know which book it was
    # for.  Passing --end still overrides, for a deliberate partial fetch.
    unknown = [v for v in volumes if v not in corpus.pages]
    if unknown:
        raise SystemExit(f"{corpus.key} has no page count for volume(s) {unknown}")

    print(f"{corpus.key}: {len(volumes)} volume(s), "
          f"{sum(corpus.pages[v] for v in volumes):,} pages")

    total = 0
    for v in volumes:
        end = args.end if args.end else corpus.pages[v]
        if end < args.start:
            raise SystemExit("--end must be >= --start")
        outdir = volume_dir(v, args.outdir).resolve()
        total += fetch_volume(v, args.start, end, outdir, args.limit)
    print(f"Done. {total:,} page(s) written.")


if __name__ == "__main__":
    main()
