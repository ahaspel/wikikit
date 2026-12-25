"""Dictionary navigation from the existing roster, taxonomy and EPUB pages."""
from __future__ import annotations

from collections import defaultdict
import html
import json
import re
from pathlib import Path
from urllib.parse import unquote, parse_qs, urlsplit

from wikikit.corpora import brand, current_corpus

from wikikit.epub import front_matter as FM
from wikikit.epub.build import _letter_of
from wikikit.export.article_json import book_order, stable_id_from_filename
from wikikit.export.download import _topic_index
from wikikit.markers import strip_title_markers
from wikikit.util.strings import fold_accents
from wikikit.xrefs.normalizer import normalize_xref_target
from wikikit.mdx.build import ROOT, article_key, topic_key, volume_key, entry_url, list_links, wrap, bundle_body, _section_slug, digest, add_article_topics, HREF_ATTR_RE


_PART_NUMBER_RE = re.compile(r"\s(?:[IVXLC]+|§.*)\.?$")


def add_reference_aliases(articles, aliases):
    """Use resolved TARGET spellings, never arbitrary link display text."""
    accepted, rejected = defaultdict(set), []
    for stem, a in articles.items():
        for x in a.get("xrefs") or []:
            target = stable_id_from_filename(x.get("target_filename") or "")
            if x.get("status") != "resolved" or target not in articles or x.get("target_section"):
                continue
            name = (x.get("normalized_target") or "").strip()
            if len(name) > 100:
                rejected.append({"from": stem, "target": target, "spelling": name, "reason": "Exceeds tested reader's 100-character lookup limit"})
                continue
            if not name or any(c in name for c in ("«", "<", ">", "#", "\n")) or "://" in name:
                rejected.append({"from": stem, "target": target, "spelling": name, "reason": "Not a plain article lookup target"})
                continue
            # A `/` is a Wikisource PAGE PATH, so the name addresses another work
            # and is not an EB1911 lookup name — `BIBLE (KING JAMES)/NUMBERS: 17:8`
            # and `UNITED STATES STATUTES AT LARGE/VOLUME 1/1ST CONGRESS/...` were
            # both indexed as headwords, stacking rows in the reader's list under
            # an article whose name they are not.  The same cross-work leak as
            # `{{DNB lkpl}}`, arriving by a different route.
            # No EB1911 title contains a `/` (checked against the whole corpus and
            # the shipped index), so this can only remove foreign addresses.
            if "/" in name:
                rejected.append({"from": stem, "target": target, "spelling": name,
                                 "reason": "Wikisource page path, not an EB1911 article name"})
                continue
            # "HELENA II" names a numbered PART of an article, not an article.
            if x.get("xref_type") == "cite" and _PART_NUMBER_RE.search(name):
                rejected.append({"from": stem, "target": target, "spelling": name,
                                 "reason": "Names a numbered part, not an article"})
                continue
            for spelling in {name, normalize_xref_target(fold_accents(name))}:
                aliases[spelling].add(target)
                accepted[spelling].add(target)
    return {"accepted": {k: sorted(v) for k, v in sorted(accepted.items())}, "rejected": rejected}


def load_contributors(articles, contributors):
    roster = json.loads((ROOT / current_corpus().derived("articles", "contributors.json")).read_text(encoding="utf-8"))
    for c in roster:
        slug = _section_slug(c["full_name"])
        entry = contributors.setdefault(slug, {"person": c, "articles": []})
        if entry["person"]["full_name"] != c["full_name"]:
            raise ValueError(f"Contributor key collision: {slug}")
        entry["person"] = c  # roster carries biography links and display names
        for a in c.get("articles") or []:
            stem = stable_id_from_filename(a["filename"])
            if stem not in articles:
                raise ValueError(f"Contributor article outside edition: {stem}")
            if stem not in entry["articles"]:
                entry["articles"].append(stem)


def full_help(count, contents):
    # The engine's instructions and contents list, then the BOOK's paragraph
    # about itself (`mdx_about.html`).  ``contents`` is [(label, entry key)] —
    # the hub pages `add_navigation` built, in order.
    return (f"<h1>{brand('short_name')}</h1><p>Complete offline reference edition: {count:,} articles{' and plates' if current_corpus().is_plate else ''}. "
            "Type an article title in the reader’s lookup box. Use its full-text search to find words within articles; initial indexing may take time.</p>"
            + list_links((label, entry_url(brand("key_prefix") + key)) for label, key in contents)
            + current_corpus().template("templates/mdx_about.html", site=brand("site"),
                                        host=brand("site").split("://", 1)[-1]))


def add_navigation(entries, articles, contributors, ct, policy, resources, source_assets):
    # _topic_index owns the topic IDs and membership mapping. The original tree
    # additionally carries notes, emphasis and unresolved printed index entries.
    flat, memberships = _topic_index(ct)
    by_path = {n["path"]: n for n in flat}

    def topic_link(n):
        return entry_url(topic_key(n["id"]))

    def nodes(node, parents):
        path = parents + [node["name"]]
        info = by_path[" > ".join(path)]
        body = "<h1>" + html.escape(" › ".join(path)) + "</h1>"
        if parents:
            body += list_links([("Parent topic", topic_link(by_path[" > ".join(parents)]))])
        for note in node.get("notes") or []:
            text, pos, parts = note.get("text", ""), 0, []
            for link in sorted(note.get("links") or [], key=lambda l: l["start"]):
                start, end = link["start"], link["end"]
                if not (pos <= start <= end <= len(text)):
                    raise ValueError("Invalid topic note offsets")
                parts.append(html.escape(text[pos:start]))
                label = html.escape(text[start:end])
                anchor = link.get("anchor") or ""
                if anchor.startswith("art:"):
                    url = policy.url_for(stable_id_from_filename(anchor[4:]))
                elif anchor in by_path:
                    url = topic_link(by_path[anchor])
                else:
                    raise ValueError(f"Unknown topic note target: {anchor}")
                parts.append(f'<a href="{url}">{label}</a>')
                pos = end
            parts.append(html.escape(text[pos:]))
            body += "<p><i>" + "".join(parts) + "</i></p>"
        children = (node.get("subsections") or []) + (node.get("children") or [])
        body += list_links((c["name"], topic_link(by_path[" > ".join(path + [c["name"]])])) for c in children)
        body += "<ul>"
        for a in node.get("articles") or []:
            label = html.escape(a.get("display") or a.get("target") or "")
            if a.get("emphasized") in (True, "True", "true"):
                label = "<b>" + label + "</b>"
            if a.get("filename"):
                stem = stable_id_from_filename(a["filename"])
                label = f'<a href="{policy.url_for(stem)}">{label}</a>'
            body += "<li>" + label + "</li>"
        entries[topic_key(info["id"])] = wrap(body + "</ul>")
        for child in children:
            nodes(child, path)

    for node in ct["categories"]:
        nodes(node, [])
    if ct["categories"]:
        entries[brand("key_prefix") + "topics"] = wrap("<h1>Topics</h1>" + list_links(
            (n["name"], topic_link(by_path[n["name"]])) for n in ct["categories"]))
    topic_by_id = {n["id"]: n for n in flat}
    for stem, a in articles.items():
        ids = memberships.get(stem + ".json", [])
        if ids:
            # Each SEGMENT gets its own link, as on the site: a topic's path is
            # stored joined ("Astronomy > General"), so walk its prefixes back
            # through `by_path` to reach every level's own page.
            paths = []
            for i in ids:
                segs = topic_by_id[i]["path"].split(" > ")
                paths.append([(s, topic_link(by_path[" > ".join(segs[:k + 1])]))
                              for k, s in enumerate(segs)])
            entries[article_key(stem)] = add_article_topics(entries[article_key(stem)], paths)

    if contributors:
        entries[brand("key_prefix") + "contributors"] = wrap("<h1>Contributors</h1>" + list_links(
            (c["person"].get("display_name") or c["person"]["full_name"], entry_url(brand("key_prefix") + "contributor:" + slug))
            for slug, c in sorted(contributors.items(), key=lambda pair: pair[1]["person"].get("display_name") or pair[1]["person"]["full_name"])))
    # The article lists: by volume, or by letter in a book of one volume.
    one_volume = current_corpus().article_volumes == 1
    hub, unit = ("Articles A–Z", "Articles under") if one_volume else ("Volumes", "Volume")
    volumes = defaultdict(list)
    for stem, a in articles.items():
        volumes[_letter_of(a["title"]) if one_volume else a["volume"]].append(stem)
    for volume, stems in sorted(volumes.items()):
        stems.sort(key=lambda s: book_order(articles[s], s))
        entries[volume_key(volume)] = wrap(f"<h1>{unit} {volume}</h1>" + list_links(
            (strip_title_markers(articles[s]["title"]), entry_url(article_key(s))) for s in stems))
    entries[brand("key_prefix") + "volumes"] = wrap(f"<h1>{hub}</h1>" + list_links(
        (f"{unit} {v}", entry_url(volume_key(v))) for v in sorted(volumes)))

    FM.DROPPED_HREFS.clear()
    book_pages = FM.book_pages()              # the book's own (`Corpus.ancillary`)
    front, guide, images = book_pages.front, book_pages.guide, book_pages.images
    if FM.DROPPED_HREFS:
        raise ValueError(f"Ancillary extraction dropped malformed source links: {FM.DROPPED_HREFS}")
    page_map = {f: brand("key_prefix") + "page:" + f for f, *_ in front + guide}
    signature_map = {c["person"].get("slug"): slug for slug, c in contributors.items()}
    name_map = {c["person"]["full_name"]: slug for slug, c in contributors.items()}

    def internalize(body):
        def href(m):
            url = html.unescape(m[2])
            u = urlsplit(url)
            if not u.netloc or u.netloc == urlsplit(brand("site")).netloc:
                base = u.path.lstrip("/")
                if base in page_map:
                    url = entry_url(page_map[base], unquote(u.fragment))
                elif base.startswith("article/"):
                    stem = base.split("/")[1]
                    url = policy.url_for(stem)
                    if u.fragment:
                        url += "#" + u.fragment
                elif base == "contributors.html":
                    query_name = parse_qs(u.query).get("q", [""])[0]
                    slug = signature_map.get(u.fragment) or name_map.get(query_name)
                    url = entry_url(brand("key_prefix") + "contributor:" + slug) if slug else entry_url(brand("key_prefix") + "contributors")
            return 'href=' + m[1] + html.escape(url, quote=True) + m[1]
        return HREF_ATTR_RE.sub(href, body)

    for name, path in images.items():
        with open(path, "rb") as source:
            data = source.read()
        resources["images/" + name] = data
    for filename, title, body, *_ in front + guide:
        body = internalize(body)
        body = bundle_body(body, resources, source_assets, sample=False)
        if not re.search(r"<h1\b", body, re.I):
            body = "<h1>" + html.escape(title) + "</h1>" + body
        entries[page_map[filename]] = wrap('<div class="frontmatter">' + body + "</div>")
    if front:
        entries[brand("key_prefix") + "introduction"] = wrap("<h1>Introduction and prefaces</h1>" + list_links(
            (title, entry_url(page_map[filename])) for filename, title, _ in front))
    # Provenance: the roster (the engine's own output), then the files the book
    # built its pages from.
    sources = [ROOT / current_corpus().derived("articles", "contributors.json")] if contributors else []
    sources += [Path(p) for p in book_pages.sources]
    # The help page's contents: the hubs built here, the book's only when it has
    # them.  The guide is named by its own hub page.
    contents = ([("Introduction and prefaces", "introduction")] if front else []) + [
        (hub, "volumes")] + [(label, key) for label, key, has in (
            ("Topics", "topics", flat), ("Contributors", "contributors", contributors)) if has]
    if guide:
        contents.append((guide[0][1], "page:" + guide[0][0]))
    stats = {"topic_count": len(flat), "front_matter_count": len(front), "guide_page_count": len(guide),
             "volume_count": len(volumes), "source_sha256": {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sources},
             "guide_image_sha256": {n: digest(resources["images/" + n]) for n in images}}
    return stats, contents
